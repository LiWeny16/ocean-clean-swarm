"""Vbot's single, interruptible queue for live commentary, audience questions and music."""

from __future__ import annotations

import itertools
import json
import logging
import queue
import threading
import time
import urllib.request
from collections import deque
from difflib import SequenceMatcher
from enum import IntEnum
from pathlib import Path
from urllib.parse import urlsplit

from arena_presenter import (
    AWAKE, Cue, INTRO, INTRO_EN, RULES, RULES_EN, RULES_KO, WakeWord,
    english, immediate_command, korean, match_cues, score_answer, specific_rule, speech_intent, speech_key, status_line, wakes_host,
)
from arena_music import ArenaMusic, FRAME_SAMPLES, FRAME_SECONDS
logger = logging.getLogger(__name__)
LATCH = Path(__file__).with_name("arena_host.estop")


class Priority(IntEnum):
    MATCH = -1
    AUDIENCE = 0
    EVENT = 1
    COMMENTARY = 2


_FACES = {
    "welcome": (88, (0, 210, 255), 2),
    "think": (43, (75, 150, 255), 2),
    "cheer": (81, (0, 255, 120), 4),
    "concern": (58, (255, 90, 20), 5),
}

# Interruptible head (+ optional LED color) choreography played while speaking.
_MOTIONS: dict[str, tuple[tuple[float, float, int, tuple[int, int, int] | None], ...]] = {
    "nod": (
        (0.20, 0.0, 260, None),
        (-0.08, 0.0, 240, None),
        (0.14, 0.0, 240, None),
    ),
    "shake_head": (
        (0.04, 0.28, 240, None),
        (0.04, -0.28, 240, None),
        (0.04, 0.22, 220, None),
    ),
    "scan": (
        (0.05, 0.30, 360, None),
        (0.05, -0.30, 440, None),
        (0.04, 0.0, 260, None),
    ),
    "droop": (
        (-0.24, 0.0, 460, None),
        (-0.18, 0.14, 340, None),
        (-0.18, -0.14, 340, None),
    ),
    "greet": (
        (0.20, 0.0, 260, None),
        (0.14, 0.26, 260, None),
        (0.14, -0.26, 260, None),
        (0.18, 0.0, 240, None),
        (-0.06, 0.0, 220, None),
    ),
    "show_zones": (
        (0.06, 0.34, 420, (0, 230, 90)),
        (0.14, 0.0, 420, (255, 50, 60)),
        (0.06, -0.34, 420, (175, 70, 255)),
        (-0.04, 0.0, 260, (0, 210, 255)),
    ),
    "alert_sway": (
        (0.04, 0.28, 240, (255, 50, 40)),
        (0.04, -0.28, 240, (255, 50, 40)),
        (-0.20, 0.0, 380, (255, 255, 255)),
        (0.08, 0.0, 260, (255, 135, 30)),
    ),
    "cheer_wiggle": (
        (0.18, 0.24, 240, None),
        (0.12, -0.24, 240, None),
        (0.20, 0.18, 220, None),
        (-0.04, 0.0, 220, None),
    ),
    "celebrate": (
        (0.20, 0.28, 220, (255, 215, 0)),
        (0.10, -0.28, 220, (0, 255, 120)),
        (0.22, 0.24, 220, (0, 210, 255)),
        (0.10, -0.24, 220, (255, 215, 0)),
        (0.18, 0.0, 240, (0, 255, 120)),
    ),
}

START = Cue("蓝色循环开赛！船长们出发！", "celebrate", "welcome")


class SpeechClock:
    """Associate the dog firmware's TTS onset and playback completion with one cue."""

    def __init__(self, text: str, req_id: str) -> None:
        self.text = speech_key(text)
        self.req_id = req_id
        self.started = threading.Event()
        self.finished = threading.Event()
        self.session: int | None = None

    def feed(self, message) -> None:
        kind = message.payload_type
        if kind == 4 and speech_key(message.payload_tts_start_event.text) == self.text:
            self.session = message.session_id
            self.started.set()
        elif kind in (5, 13) and self.started.is_set() and message.session_id == self.session:
            self.finished.set()
        elif kind == 15 and message.payload_machine_language_event.req_id == self.req_id:
            self.session = message.session_id


def _wait(event: threading.Event, cancel: threading.Event, timeout: float) -> bool:
    end = time.monotonic() + timeout
    while not cancel.is_set():
        left = end - time.monotonic()
        if event.wait(max(0, min(0.04, left))):
            return not cancel.is_set()
        if left <= 0:
            break
    return False


def _result(future, timeout: float, cancel: threading.Event):
    ready = threading.Event()
    future.add_done_callback(lambda _: ready.set())
    if _wait(ready, cancel, timeout):
        return future.result()
    return None


def _matches_playback(text: str, spoken: str) -> bool:
    if text in spoken:
        return True
    if min(len(text), len(spoken)) < 5:
        return False
    matcher = SequenceMatcher(None, text, spoken, autojunk=False)
    anchor = matcher.find_longest_match()
    if anchor.size < 2:
        return False
    offset = anchor.b - anchor.a
    starts = range(max(0, offset - 2), min(len(spoken), max(0, offset) + 3))
    for start in starts:
        for extra in (-2, 0, 2):
            matcher.set_seq2(spoken[start:start + len(text) + extra])
            if matcher.ratio() >= .76:
                return True
    return False


class ArenaHost:
    def __init__(self, bridge, hub_url: str) -> None:
        from aorta_msgs.msg import AsrResult, VoiceEvent
        from rclpy.qos import QoSProfile, ReliabilityPolicy
        from speech_msgs.srv import SpeechControl
        from std_srvs.srv import SetBool

        self.bridge = bridge
        self._control_msg = SetBool
        self._control = bridge.create_client(SetBool, "/locomotion/control_enable")
        self._speech_msg = SpeechControl
        self._speech_control = bridge.create_client(SpeechControl, "/speech_control")
        qos = QoSProfile(depth=16, reliability=ReliabilityPolicy.BEST_EFFORT)
        self._asr_sub = bridge.create_subscription(AsrResult, "/speech/asr_result", self._native_asr, qos)
        self._voice_sub = bridge.create_subscription(VoiceEvent, "/voice/event", self._voice, qos)
        self._arena_url = f"http://{urlsplit(hub_url).hostname}:8080/api/state"
        self._http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._jobs: queue.PriorityQueue = queue.PriorityQueue(maxsize=10)
        self._counter = itertools.count()
        self._guard = threading.RLock()
        self._cancel = threading.Event()
        self._closed = threading.Event()
        self._stopped = True
        self._latched = LATCH.is_file()
        self._clock: SpeechClock | None = None
        self._playback_requested_at = 0.0
        self._turn: tuple[Priority, threading.Event] | None = None
        self._audience_revision = 0
        self._snapshot: tuple[float, dict] | None = None
        self._refresh = threading.Event()
        self._phase_hint: tuple[str, float] | None = None
        self._music = None
        self._music_timer = None
        try:
            self._music = ArenaMusic.on_robot(bridge)
            self._music_timer = bridge.create_timer(FRAME_SECONDS, self._music_tick)
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            logger.warning("Arena music unavailable (%s)", exc)
        self._wake = WakeWord()
        self._heard: tuple[str, float] = ("", 0.0)
        self._spoken: deque[tuple[str, float]] = deque(maxlen=5)
        self._input = None
        try:
            from local_voice import LocalVoice

            self._input = LocalVoice(
                bridge, self._hear, can_listen=lambda: not self._stopped and not self._closed.is_set(),
                multilingual_listen=lambda: self._wake.active(time.monotonic()),
                keep_streaming=lambda text: (wakes_host(text) or immediate_command(text) == "quiet"
                                             or speech_intent(text) in ("rules", "score")),
                on_partial=self._hear_partial,
            )
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            logger.warning("Local audience audio unavailable (%s)", type(exc).__name__)
        self._threads = [
            threading.Thread(target=self._poll, daemon=True, name="arena-facts"),
            threading.Thread(target=self._perform, daemon=True, name="arena-host"),
            threading.Thread(target=self._take_voice_control, daemon=True, name="arena-voice-setup"),
        ]
        for thread in self._threads:
            thread.start()
        logger.info("Arena host mode ready; waiting for Hub control state and ASR")

    def _take_voice_control(self) -> None:
        request = self._speech_msg.Request
        while not self._closed.is_set():
            if not self._speech_control.wait_for_service(timeout_sec=2):
                self._closed.wait(3)
                continue
            cmd = request(request_type=request.REQUEST_SET_CMD_RECOGNITION, enable=False,
                          mode=request.CMD_RECOGNITION_MODE_OFF)
            chat = request(request_type=request.REQUEST_SET_CHAT_FUNCTION, enable=False)
            try:
                applied = _result(self._speech_control.call_async(cmd), 1.5, self._closed)
                result = _result(self._speech_control.call_async(chat), 1.5, self._closed)
                query = request(request_type=request.REQUEST_QUERY_CMD_RECOGNITION)
                state = _result(self._speech_control.call_async(query), 1.5, self._closed)
            except Exception:
                self._closed.wait(3)
                continue
            if applied and applied.success and result and result.success and state and state.success and not (
                state.cmd_recognition_status or state.chat_function_status
            ):
                logger.info("Arena voice takeover confirmed; local voice=%s", self._input is not None)
                return
            logger.warning("Vendor command/chat setup pending; retrying")
            self._closed.wait(5)

    def _clear_turns(self) -> None:
        self._cancel.set()
        self._interrupt(stop_output=False)
        self._wake.reset()
        self._phase_hint = None
        self._heard = ("", 0.0)
        if self._input:
            self._input.discard()
        self._discard_jobs()

    def control(self, action: str) -> bool:
        with self._guard:
            if action in ("stop", "hold"):
                if action == "hold" and self._stopped:
                    return False
                self._stopped = True
                self._clear_turns()
                if action == "stop":
                    self._latched = True
                    try:
                        LATCH.touch(mode=0o600, exist_ok=True)
                    except OSError:
                        logger.exception("Vbot emergency-stop latch could not be saved")
                    self.bridge.stop_host_outputs()
                    if self._control.service_is_ready():
                        self._control.call_async(self._control_msg.Request(data=False))
                else:
                    self.bridge.interrupt_host_output()
                logger.info("Arena host control %s; stopped=true", action)
                return False
            if action not in ("sync", "resume") or self._closed.is_set():
                return False
            if self._latched:
                if action != "resume":
                    return False
                try:
                    LATCH.unlink(missing_ok=True)
                except OSError:
                    logger.exception("Cannot clear Vbot emergency-stop latch")
                    return False
                self._latched = False
            if self._stopped:
                self._cancel = threading.Event()
                self._stopped = False
                logger.info("Arena host control %s; stopped=false", action)
            return True

    def close(self) -> None:
        self.control("hold")
        self._closed.set()
        self._refresh.set()
        if self._music_timer is not None:
            self._music_timer.cancel()
        self._cancel.set()
        if self._input:
            self._input.close()

    def react(self, cmd: dict) -> None:
        event = str(cmd.get("event", ""))
        text = str(cmd.get("text", "")).strip()
        if event in ("cheer", "taunt", "sad"):
            if not text:
                return
            motion = str(cmd.get("motion", "")).strip()
            fallback = (
                "shake_head"
                if event == "taunt"
                else "droop"
                if event == "sad"
                else "cheer_wiggle"
            )
            action = motion if motion in _MOTIONS else fallback
            expression = (
                "think"
                if event == "taunt"
                else "concern"
                if event == "sad"
                else "cheer"
            )
            self._enqueue(Priority.EVENT, Cue(text, action, expression))
            return
        if event not in ("welcome", "scored", "penalty", "victory"):
            return
        with self._guard:
            if self._stopped or self._closed.is_set():
                return
            if event in ("welcome", "victory"):
                self._phase_hint = ("running" if event == "welcome" else "finished", time.monotonic())
            self._refresh.set()

    def _discard_jobs(self) -> None:
        while True:
            try:
                self._jobs.get_nowait()
            except queue.Empty:
                return

    def _enqueue(self, priority: Priority, item: Cue | str) -> None:
        with self._guard:
            if self._stopped or self._closed.is_set():
                return
            if priority == Priority.MATCH:
                self._interrupt()
                self._discard_jobs()
            try:
                self._jobs.put_nowait((priority, next(self._counter), time.monotonic(), self._cancel,
                                       self._audience_revision, item))
            except queue.Full:
                logger.debug("Arena host queue at capacity")

    def _native_asr(self, message) -> None:
        if not self._closed.is_set():
            self._hear(message.text)

    def _interrupt(self, *, stop_output: bool = True) -> None:
        active = self._turn
        if active is None or active[1].is_set():
            return
        active[1].set()
        if stop_output:
            self.bridge.interrupt_host_output()
            logger.info("Arena voice interrupted by audience")

    def _is_echo(self, key: str, now: float) -> bool:
        key = key.replace("heysirie", "heysiri").replace("heisiri", "heysiri")
        if self._clock and len(key) >= 2 and _matches_playback(key, self._clock.text):
            return True
        return len(key) >= 2 and any(now - at < 3 and _matches_playback(key, spoken)
                                     for spoken, at in self._spoken)

    def _conversation_candidate(self, key: str, now: float, *, final: bool) -> bool:
        if self._clock is None:
            return True
        if now - self._playback_requested_at < .48:
            return False
        return len(key) >= (4 if final else 6)

    def _hear_partial(self, text: str) -> None:
        key = speech_key(text)
        now = time.monotonic()
        with self._guard:
            if self._stopped or not key or self._is_echo(key, now):
                return
            wake = wakes_host(text)
            command = immediate_command(text)
            if wake:
                self._interrupt()
                return
            if self._turn and (command == "quiet" or key in ("停一下", "等等", "wait")):
                self._wake.open(now)
                self._interrupt()
                return
            if (self._wake.active(now) and speech_intent(text) in ("score", "rules")
                    and self._conversation_candidate(key, now, final=False)):
                self._interrupt()

    def _hear(self, text: str) -> None:
        text = text.strip()[:250]
        key = speech_key(text)
        if key[:4] in ("打头大头", "打头打头", "大头打头"):
            key = "大头大头" + key[4:]
        now = time.monotonic()
        with self._guard:
            if self._stopped or not key or (key == self._heard[0] and now - self._heard[1] < 1.5):
                return
            if self._is_echo(key, now):
                return
            command = immediate_command(text)
            wake = wakes_host(text)
            if (not wake and command != "quiet" and
                    (speech_intent(text) not in ("rules", "score", "intro", "capabilities")
                     or not self._conversation_candidate(key, now, final=True))):
                return
            request = self._wake.accept(text, now)
            if request is None:
                return
            self._interrupt()
            self._audience_revision += 1
            self._heard = key, now
            if wake:
                logger.info("Arena host wake accepted")
            if isinstance(request, Cue):
                self._enqueue(Priority.AUDIENCE, request)
                return
            if immediate_command(request) != "quiet":
                self._enqueue(Priority.AUDIENCE, request)

    def _fresh_snapshot(self) -> dict | None:
        snapshot = self._snapshot
        return snapshot[1] if snapshot and time.monotonic() - snapshot[0] < 1.25 else None

    def _music_tick(self) -> None:
        with self._guard:
            snapshot = self._fresh_snapshot()
            phase = snapshot.get("match_state") if snapshot else None
            if self._stopped or self._closed.is_set():
                phase = "idle"
            remaining_s = (
                None
                if (snapshot and snapshot.get("continuous_demo"))
                else (snapshot.get("remaining_s") if snapshot else None)
            )
            self._music.tick(phase, speaking=self._clock is not None, remaining_s=remaining_s)

    def _voice(self, message) -> None:
        with self._guard:
            if message.payload_type == 1:
                keyword = message.payload_wake_up_event.keyword.strip()
                if wakes_host(keyword):
                    self._hear(keyword)
            elif self._clock:
                self._clock.feed(message)

    def _read_snapshot(self) -> dict:
        with self._http.open(self._arena_url, timeout=1.0) as response:
            snap = json.loads(response.read(128 * 1024))
        if not isinstance(snap, dict) or snap.get("type") != "arena_state":
            raise ValueError("Expected arena_state from the referee")
        return snap

    def _observe_match(self, snap: dict) -> None:
        with self._guard:
            now = time.monotonic()
            previous = self._fresh_snapshot()
            phase = snap.get("match_state")
            before = self._snapshot[1].get("match_state") if self._snapshot else None
            self._snapshot = now, snap
            hinted = False
            if self._phase_hint:
                target, when = self._phase_hint
                hinted = target == phase and now - when < 2
                if hinted or now - when >= 2:
                    self._phase_hint = None
            if self._stopped or self._closed.is_set():
                return
            if before != phase:
                if phase == "running" and before == "paused":
                    self._enqueue(Priority.MATCH, Cue("比赛继续，船长们回到赛场！", "nod", "welcome"))
                elif phase == "running" and (before in ("idle", "preparing") or hinted):
                    self._enqueue(Priority.MATCH, START)
                elif phase == "paused" and before == "running":
                    self._enqueue(Priority.MATCH, Cue("裁判暂停了比赛，倒计时已暂停。", "droop", "concern"))
                elif phase == "finished" and (before in ("running", "paused", "preparing") or hinted):
                    self._enqueue(Priority.MATCH, Cue(status_line(snap), "celebrate", "cheer"))
            for cue in match_cues(previous, snap):
                self._enqueue(Priority.COMMENTARY, cue)

    def _poll(self) -> None:
        while not self._closed.is_set():
            self._refresh.wait(.32)
            self._refresh.clear()
            if self._closed.is_set():
                return
            try:
                self._observe_match(self._read_snapshot())
            except (OSError, ValueError, TypeError):
                continue

    def _perform(self) -> None:
        while not self._closed.is_set():
            try:
                priority, _, queued, scope, revision, item = self._jobs.get(timeout=0.25)
            except queue.Empty:
                continue
            deadline = 12 if priority <= Priority.AUDIENCE else 5
            with self._guard:
                if scope.is_set() or time.monotonic() - queued > deadline:
                    continue
                if priority == Priority.COMMENTARY and (self._fresh_snapshot() or {}).get("match_state") != "running":
                    continue
                if priority == Priority.AUDIENCE and revision != self._audience_revision:
                    continue
                turn = self._turn = priority, threading.Event()
                cancel = turn[1]
            try:
                cues = (item,) if isinstance(item, Cue) else self._answer(item)
                for cue in cues:
                    if cancel.is_set():
                        break
                    self._present(cue, cancel)
            except Exception as exc:
                logger.warning("Arena host turn unavailable (%s)", type(exc).__name__)
            finally:
                with self._guard:
                    if self._turn is turn:
                        self._turn = None
                    if priority == Priority.AUDIENCE and not scope.is_set() and not cancel.is_set():
                        self._wake.reply_finished(time.monotonic())

    def _answer(self, text: str) -> tuple[Cue, ...]:
        intent = speech_intent(text)
        if intent == "rules":
            logger.info("Audience requested Blue Cycle rules")
            detail = specific_rule(text)
            if detail is not None:
                return (detail,)
            return RULES_KO if korean(text) else RULES_EN if english(text) else RULES
        if intent == "score":
            return (Cue(score_answer(text, self._fresh_snapshot()), "nod", "think"),)
        return (INTRO_EN if english(text) else INTRO,)

    def _play_wake(self, clock: SpeechClock, cancel: threading.Event) -> bool:
        audio = self._music.wake_prompt
        start = time.monotonic()
        for i in range(0, len(audio), FRAME_SAMPLES):
            with self._guard:
                if self._stopped or cancel.is_set():
                    return False
                self._music.play_frame(audio[i:i + FRAME_SAMPLES])
                clock.started.set()
            deadline = start + (i // FRAME_SAMPLES + 1) * FRAME_SECONDS
            if cancel.wait(max(0, deadline - time.monotonic())):
                return False
        clock.finished.set()
        logger.info("Arena wake acknowledgement played on speaker")
        return True

    def _start_speech(self, text: str, req_id: str, cancel: threading.Event) -> bool:
        deadline = time.monotonic() + 4
        while not cancel.is_set():
            for check in (True, False):
                with self._guard:
                    if self._stopped or cancel.is_set():
                        return False
                    future = self.bridge.speak(text, req_id, pre_check=check)
                result = _result(future, 1.5, cancel) if future is not None else None
                if result is not None and result.success:
                    continue
                reason = getattr(result, "message", "no acknowledgement")
                if reason == "BRIDGE_COMMAND_OWNER_BUSY" and time.monotonic() < deadline:
                    cancel.wait(.25)
                    break
                if not cancel.is_set():
                    logger.warning("Vbot speech unavailable for %s (%s)", req_id, reason)
                return False
            else:
                return True
        return False

    def _perform_motion(
        self,
        cue: Cue,
        req_id: str,
        cancel: threading.Event,
        speech_done: threading.Event,
        led_mode: int,
    ) -> None:
        steps = _MOTIONS.get(cue.action, ())
        if not steps:
            return
        moved_head = False
        wiggled = False
        passes = 2 if cue.action in ("greet", "show_zones", "alert_sway", "celebrate") else 1
        try:
            for cycle in range(passes):
                if cycle > 0 and (speech_done.is_set() or cancel.is_set() or cancel.wait(0.25)):
                    break
                for index, (pitch, yaw, duration_ms, rgb_override) in enumerate(steps):
                    if cancel.is_set() or (cycle > 0 and speech_done.is_set()):
                        return
                    with self._guard:
                        if self._stopped or cancel.is_set():
                            return
                        self.bridge._move_head(
                            min(0.22, max(-0.32, pitch)),
                            min(0.66, max(-0.66, yaw)),
                            f"{req_id}-head-{cycle}-{index}",
                            duration_ms,
                        )
                        moved_head = True
                        if rgb_override is not None:
                            self.bridge.set_light(
                                list(rgb_override),
                                led_mode,
                                f"{req_id}-light-{cycle}-{index}",
                                duration_ms=max(1200, duration_ms + 600),
                            )
                    if cancel.wait(duration_ms / 1000.0):
                        return
                if (
                    cycle == 0
                    and cue.action in ("cheer_wiggle", "celebrate")
                    and getattr(self.bridge, "loco_action", "") == "RL_TROT"
                ):
                    for yaw_vel in (0.55, -0.55):
                        with self._guard:
                            if self._stopped or cancel.is_set():
                                return
                            self.bridge.host_turn(yaw_vel)
                            wiggled = True
                        if cancel.wait(0.22):
                            return
                    with self._guard:
                        self.bridge.host_turn(0.0)
        finally:
            if wiggled:
                with self._guard:
                    self.bridge.host_turn(0.0)
            if moved_head:
                with self._guard:
                    self.bridge._move_head(0.0, 0.0, req_id + "-head-rest", 260)

    def _present(self, cue: Cue, cancel: threading.Event) -> bool:
        req_id = f"ocean-host-{next(self._counter)}"
        clock = SpeechClock(cue.text, req_id)
        with self._guard:
            if cancel.is_set():
                return False
            self._clock = clock
            if self._turn and self._turn[0] == Priority.AUDIENCE:
                self._wake.reply_finished(time.monotonic())
            if self._input and cue != AWAKE:
                self._input.discard()
            self._playback_requested_at = time.monotonic()
            self._spoken.append((clock.text, self._playback_requested_at))
        speech_done = threading.Event()
        motion_thread: threading.Thread | None = None
        try:
            if cue == AWAKE and self._music is not None:
                try:
                    return self._play_wake(clock, cancel)
                except (OSError, RuntimeError, ValueError) as exc:
                    logger.warning("Local wake playback unavailable (%s)", exc)
            if not self._start_speech(cue.text, req_id, cancel):
                return False
            # The native playback emits a start and completion notification.
            # The timeout also covers firmware revisions without those events.
            _wait(clock.started, cancel, .8)
            started_at = time.monotonic()
            emotion, rgb, led_mode = _FACES.get(cue.expression, _FACES["welcome"])
            with self._guard:
                if cancel.is_set():
                    return False
                self.bridge.play_emotion(emotion, req_id + "-face")
                self.bridge.set_light(list(rgb), led_mode, req_id + "-light")
            if cue.action in _MOTIONS:
                motion_thread = threading.Thread(
                    target=self._perform_motion,
                    args=(cue, req_id, cancel, speech_done, led_mode),
                    daemon=True,
                )
                motion_thread.start()
            duration = len(cue.text.split()) / 2.25 if english(cue.text) else len(cue.text) / 4.4
            deadline = min(19.0, max(3.5, duration + 1.6))
            _wait(clock.finished, cancel, max(0.0, deadline - (time.monotonic() - started_at)))
            return clock.started.is_set() and not cancel.is_set()
        finally:
            speech_done.set()
            if motion_thread is not None:
                motion_thread.join(timeout=0.3 if cancel.is_set() else 2.5)
            with self._guard:
                if self._clock is clock:
                    self._clock = None
                if clock.started.is_set():
                    self._spoken.append((clock.text, time.monotonic()))
