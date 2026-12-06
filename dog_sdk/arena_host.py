"""Vbot's single, interruptible queue for live commentary, conversation and actions."""

from __future__ import annotations

import asyncio
import base64
import itertools
import json
import logging
import queue
import threading
import time
import urllib.request
from collections import deque
from collections.abc import Iterable, Iterator
from contextlib import closing
from difflib import SequenceMatcher
from enum import IntEnum
from pathlib import Path
from urllib.parse import urlsplit

from arena_presenter import (
    Cue, HOST_SYSTEM, INTRO, INTRO_EN, RULES, RULES_EN, RULES_KO, WakeWord,
    english, immediate_command, korean, match_cues, speakable_segments, speech_intent, speech_key, status_line, wakes_host,
)
from arena_tools import CAPABILITY_EN, CAPABILITY_LINE, TOOLS, ToolResult, checked_args, select_tools
from arena_music import ArenaMusic, FRAME_SECONDS
from face_roster import FaceRoster, MODELS, DETECTOR, RECOGNIZER, ROSTER
from model_commentary import ToolCall

logger = logging.getLogger(__name__)
LATCH = Path(__file__).with_name("arena_host.estop")


class Priority(IntEnum):
    MATCH = -1
    AUDIENCE = 0
    REFEREE = 1
    COMMENTARY = 2


_FACES = {
    "welcome": (88, (0, 210, 255)),
    "think": (43, (75, 150, 255)),
    "cheer": (81, (0, 255, 120)),
    "concern": (58, (255, 135, 30)),
}

# Pitch, yaw and duration for individual, interruptible head motions.
_MOTIONS = {
    "nod": ((0.18, 0, 260), (-0.07, 0, 240)),
    "shake_head": ((0.03, 0.24, 250), (0.03, -0.24, 250)),
    "scan": ((0.03, 0.26, 390), (0.03, -0.26, 510)),
    "look_left": ((0.02, 0.25, 480),),
    "look_right": ((0.02, -0.25, 480),),
    "droop": ((-0.22, 0, 430),),
    "cheer_wiggle": ((0.17, 0.22, 250), (0.17, -0.22, 250), (0.20, 0, 260)),
}
_DIRECT = {
    "点头": Cue("收到，给你一个认真的点头！", "nod"),
    "摇头": Cue("汪，摇一下给你看。", "shake_head"),
    "低头": Cue("低头看看海面。", "droop", "think"),
    "向左看": Cue("我看看左边。", "look_left", "think"),
    "向右看": Cue("我看看右边。", "look_right", "think"),
    "跳舞": Cue("海港庆祝舞来啦！", "cheer_wiggle", "cheer"),
    "转圈": Cue("小汪来转一下！", "turn", "cheer"),
    "站起来": Cue("好，我站起来当裁判助手。", "stand", "welcome"),
    "站好": Cue("小汪站好。", "stand", "welcome"),
    "趴下": Cue("收到，我趴低一点看。", "laydown", "welcome"),
}
_DIRECT_EN = {
    "nod": Cue("A very serious captain's nod!", "nod"),
    "shake your head": Cue("Here's my best head shake.", "shake_head"),
    "look left": Cue("Looking left, captain.", "look_left", "think"),
    "look right": Cue("Looking right, captain.", "look_right", "think"),
    "dance": Cue("Time for my harbor dance!", "cheer_wiggle", "cheer"),
    "turn around": Cue("One little harbor turn!", "turn", "cheer"),
    "stand up": Cue("Standing by, captain.", "stand"),
    "lie down": Cue("I'll watch from down here.", "laydown"),
}
_REACTIONS = {
    "welcome": Cue("蓝色循环开赛！船长们出发，大瓜来报分！", "nod", "welcome"),
    "cheer": Cue("新船长到港！请放心，海龟已经把吃瓜位置占好了。", "cheer_wiggle", "cheer"),
    "encourage": Cue("船长稳住，装满垃圾的海面才是我们的对手。", "nod"),
    "taunt": Cue("蓝车又来抢镜了！各位船长，给镜头留点好看的。", "scan", "think"),
    "sad": Cue("哎哟，海风有点大。船长稳一下，机会还在。", "droop", "concern"),
}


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
    def __init__(self, bridge, model, hub_url: str) -> None:
        from aorta_msgs.msg import AsrResult, VoiceEvent
        from camera_msgs.msg import JpegRequest
        from camera_msgs.srv import GetJpegImages
        from rclpy.qos import QoSProfile, ReliabilityPolicy
        from speech_msgs.srv import SpeechControl
        from std_srvs.srv import SetBool

        self.bridge = bridge
        self.model = model
        self._jpeg_msg = JpegRequest
        self._jpeg_service = GetJpegImages
        self._camera = bridge.create_client(GetJpegImages, "/get_jpeg_images")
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
        self._stop_generation = 0
        self._restore_request = None
        self._restore_started = 0.0
        self._voice_ready = False
        self._latched = LATCH.is_file()
        self._inhibited = self._latched
        self._clock: SpeechClock | None = None
        self._playback_requested_at = 0.0
        self._turn: tuple[Priority, threading.Event] | None = None
        self._audience_revision = 0
        self._gaze_revision = 0
        self._gaze_yaw = 0.0
        self._gaze_pitch = 0.0
        self._head_gaze_sent: tuple[float, float] | None = None
        self._head_gesture_until = 0.0
        self._partial_wake_at: float | None = None
        self._snapshot: tuple[float, dict] | None = None
        self._music_timer = None
        try:
            self._music = ArenaMusic.on_robot(bridge)
            self._music_timer = bridge.create_timer(FRAME_SECONDS, self._music_tick)
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            logger.warning("Arena music unavailable (%s)", exc)
        self._events: deque[tuple[float, str]] = deque(maxlen=8)
        self._history: deque[dict] = deque(maxlen=6)
        self._wake = WakeWord()
        self._heard: tuple[str, float] = ("", 0.0)
        self._spoken: deque[tuple[str, float]] = deque(maxlen=5)
        self._roster: FaceRoster | None = None
        self._input = None
        self._follow = None
        self._direction = None
        try:
            from local_voice import LocalVoice

            self._input = LocalVoice(
                bridge, self._hear, can_listen=lambda: self._voice_ready and not self._stopped,
                multilingual_listen=lambda: self._wake.active(time.monotonic()),
                keep_streaming=lambda text: immediate_command(text) is not None,
                on_partial=self._hear_partial,
            )
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            logger.warning("Local audience audio unavailable (%s)", type(exc).__name__)
        try:
            from vision_follow import VisionFollow

            self._follow = VisionFollow(bridge, before_motion=self._follow_block,
                                        publish_velocity=self._follow_velocity, allow_motion=self._can_follow)
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            logger.warning("Local visual following unavailable (%s)", type(exc).__name__)
        try:
            from speaker_direction import SpeakerDirection

            self._direction = SpeakerDirection(bridge)
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            logger.warning("Acoustic direction unavailable (%s)", type(exc).__name__)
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
        for delay in (0, 1, 3):
            if self._closed.wait(delay):
                return
            if not self._speech_control.wait_for_service(timeout_sec=2):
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
                continue
            if applied and applied.success and result and result.success and state and state.success and not (
                state.cmd_recognition_status or state.chat_function_status
            ):
                self._voice_ready = True
                logger.info("Arena voice takeover confirmed; local voice=%s", self._input is not None)
                return
        logger.error("Arena voice takeover could not confirm disabled vendor command and chat modes")

    def _clear_turns(self) -> None:
        self._cancel.set()
        self._interrupt(stop_output=False)
        self._wake.reset()
        self._history.clear()
        self._gaze_revision += 1
        self._gaze_yaw = 0.0
        self._gaze_pitch = 0.0
        self._head_gaze_sent = None
        self._head_gesture_until = 0.0
        self._partial_wake_at = None
        if self._input:
            self._input.discard()
        self._discard_jobs()
        if self._follow:
            self._follow.stop()
        self.bridge.stop_host_outputs()

    async def confirm_control(self, action: str) -> bool:
        with self._guard:
            epoch = self._stop_generation
        while True:
            enabled = await asyncio.to_thread(self.control, action, expected_epoch=epoch)
            with self._guard:
                if enabled or self._latched or epoch != self._stop_generation or self._closed.is_set():
                    return enabled
            if action != "sync":
                return False
            # A temporary link hold isn't a field emergency stop. Wait for the
            # native service before acknowledging an ordinary reconnect.
            await asyncio.sleep(.25)

    def control(self, action: str, *, expected_epoch: int | None = None) -> bool:
        with self._guard:
            if expected_epoch is not None and expected_epoch != self._stop_generation:
                return False
            if action == "sync" and self._latched:
                return False
            if action in ("stop", "hold"):
                if action == "hold" and self._stopped:
                    return False
                self._stopped = True
                self._stop_generation += 1
                self._restore_request = None
                if action == "stop":
                    self._latched = True
                    try:
                        LATCH.touch(mode=0o600, exist_ok=True)
                    except OSError:
                        logger.error("Vbot emergency-stop latch could not be saved")
                self._clear_turns()
                if self._control.service_is_ready():
                    self._control.call_async(self._control_msg.Request(data=False))
                    self._inhibited = True
                logger.info("Arena host control %s; stopped=true", action)
                return False
            if not self._stopped:
                return True
            generation = self._stop_generation
            request = None
            if self._inhibited:
                if not self._control.service_is_ready():
                    logger.warning("Cannot resume Vbot: locomotion control service unavailable")
                    return False
                if self._restore_request is None or (not self._restore_request.done()
                        and time.monotonic() - self._restore_started > 5):
                    self._restore_started = time.monotonic()
                    self._restore_request = self._control.call_async(self._control_msg.Request(data=True))
                request = self._restore_request
        if request is not None:
            restored = request.result() if request.done() else _result(request, 1.0, self._closed)
            if restored is None:
                logger.warning("Vbot locomotion resume pending; retaining request for confirmation")
                return False
            if not restored.success:
                logger.warning("Cannot resume Vbot: locomotion control declined (%s)", restored.message)
                with self._guard:
                    if self._restore_request is request:
                        self._restore_request = None
                return False
        with self._guard:
            if generation != self._stop_generation or self._closed.is_set():
                return False
            if not self._stopped:
                return True
            if action == "resume" and self._latched:
                try:
                    LATCH.unlink(missing_ok=True)
                except OSError:
                    logger.exception("Cannot clear Vbot emergency-stop latch")
                    if self._control.service_is_ready():
                        self._control.call_async(self._control_msg.Request(data=False))
                    return False
                self._latched = False
            self._inhibited = False
            self._restore_request = None
            self._cancel = threading.Event()
            self._stopped = False
            logger.info("Arena host control %s; stopped=false", action)
            return True

    def close(self) -> None:
        self.control("hold")
        self._closed.set()
        if self._music_timer is not None:
            self._music_timer.cancel()
        self._cancel.set()
        if self._input:
            self._input.close()
        if self._follow:
            self._follow.close()
        if self._direction:
            direction_close = getattr(self._direction, "close", None)
            if direction_close:
                direction_close()

    def react(self, cmd: dict) -> None:
        event = str(cmd.get("event", "cheer"))
        if event == "welcome":
            if self._follow:
                self._follow.stop()
            self._enqueue(Priority.MATCH, _REACTIONS[event])
            return
        elif event == "victory":
            with self._guard:
                if self._stopped or self._closed.is_set():
                    return
                scope = self._cancel
            snap = self._fresh_snapshot()
            if not snap or snap.get("match_state") != "finished":
                try:
                    snap = self._read_snapshot()
                except (OSError, ValueError, TypeError):
                    snap = None
            if snap and snap.get("match_state") == "finished":
                line = status_line(snap)
            elif snap and snap.get("match_state") in ("running", "preparing"):
                return
            else:
                line = "比赛结束，等待裁判公布名次。"
            with self._guard:
                if scope.is_set() or self._stopped or self._closed.is_set():
                    return
                self._enqueue(Priority.MATCH, Cue(line, "cheer_wiggle", "cheer"))
            return
        else:
            cue = _REACTIONS.get(event, _REACTIONS["encourage"])
        self._enqueue(Priority.REFEREE, cue)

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
        if self._voice_ready and not self._closed.is_set():
            self._hear(message.text)

    def _interrupt(self, *, stop_output: bool = True) -> None:
        active = self._turn
        if active is None or active[1].is_set():
            return
        active[1].set()
        if self.model:
            self.model.abort_stream()
        if stop_output:
            self.bridge.interrupt_host_output()
            self._head_gesture_until = 0.0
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
            if command == "follow_stop" and self._follow and self._follow.active:
                self._hear(text)
                return
            if wake:
                if self._partial_wake_at is None or now - self._partial_wake_at > 6:
                    self._partial_wake_at = now
                    self._interrupt()
                    self._request_gaze(now)
                return
            if self._turn and (command == "quiet" or key in ("停一下", "等等", "wait")):
                self._wake.open(now)
                self._interrupt()
                return
            if self._wake.active(now) and (command or key == "停" or self._conversation_candidate(key, now, final=False)):
                self._interrupt()

    def _hear(self, text: str) -> None:
        text = text.strip()[:250]
        key = speech_key(text)
        now = time.monotonic()
        with self._guard:
            duplicate_window = 3.2 if immediate_command(text) == "follow_stop" else 1.5
            if self._stopped or not key or (key == self._heard[0] and now - self._heard[1] < duplicate_window):
                return
            if self._is_echo(key, now):
                return
            command = immediate_command(text)
            if self._follow and self._follow.active and command == "follow_stop":
                self._interrupt()
                self._audience_revision += 1
                self._cancel_follow(english(text))
                self._heard = key, now
                return
            wake = wakes_host(text)
            if not (wake or command or self._conversation_candidate(key, now, final=True)):
                return
            continuing = self._wake.active(now)
            request = self._wake.accept(text, now)
            if request is None:
                return
            if wake or not continuing:
                self._history.clear()
            self._interrupt()
            self._audience_revision += 1
            self._heard = key, now
            if wake:
                logger.info("Arena host wake accepted")
                if self._partial_wake_at is None or now - self._partial_wake_at > 8:
                    self._request_gaze(now)
                self._partial_wake_at = None
            if isinstance(request, Cue):
                self._enqueue(Priority.AUDIENCE, request)
                return
            command = immediate_command(request)
            if command == "follow_stop":
                self._cancel_follow(english(request))
            elif command == "quiet":
                return
            else:
                self._enqueue(Priority.AUDIENCE, request)

    def _request_gaze(self, now: float) -> None:
        if self._follow and self._follow.active:
            return
        self._gaze_revision += 1
        revision, scope = self._gaze_revision, self._cancel
        direction = self._direction.estimate(at=now) if self._direction else None
        hint = direction.yaw_rad if direction else None
        if direction is not None:
            self._aim_head(hint, revision, direction.source)
        if self._follow and hasattr(self._follow, "bearing"):
            threading.Thread(target=self._visual_gaze, args=(revision, scope, hint),
                             daemon=True, name="arena-speaker-gaze").start()

    def _visual_gaze(self, revision: int, scope: threading.Event, hint: float | None) -> None:
        from vision_follow import Stamp, VISION_AGE

        started = time.monotonic()
        last_seen = started
        target = None
        used_body_hint = False
        reported = False
        try:
            if hint is not None and scope.wait(.18):
                return
            while not scope.is_set():
                with self._guard:
                    now = time.monotonic()
                    if (revision != self._gaze_revision or self._stopped or self._follow.active
                            or not (self._wake.active(now) or now - started < 5)):
                        return
                image = self._camera_capture(scope)
                if image is not None:
                    frame = bytes(image.data)
                    stamped = Stamp.from_ros(image.header.stamp, VISION_AGE)
                    track_face = getattr(self._follow, "face_target", None)
                    candidate = track_face(frame, previous=target, hint_yaw=hint, captured_at=stamped.captured
                                           ) if track_face and stamped else None
                    if candidate is not None:
                        target = candidate
                        last_seen = time.monotonic()
                        with self._guard:
                            if self._aim_head(candidate.yaw_rad, revision, "face",
                                              pitch=candidate.pitch_rad, log=not reported):
                                reported = True
                    elif target is None and hint is None and not used_body_hint:
                        yaw = self._follow.bearing(frame)
                        if yaw is not None:
                            with self._guard:
                                self._aim_head(yaw, revision, "camera")
                            used_body_hint = True
                if time.monotonic() - last_seen > (1.3 if target else 3.0):
                    return
                if scope.wait(.20):
                    return
        except Exception as exc:
            logger.debug("Visual gaze unavailable (%s)", type(exc).__name__)

    def _aim_head(self, yaw: float, revision: int, source: str, *,
                  pitch: float = .02, log: bool = True) -> bool:
        if self._stopped or revision != self._gaze_revision or self._follow and self._follow.active:
            return False
        yaw = min(.66, max(-.66, yaw))
        pitch = min(.20, max(-.32, pitch))
        self._gaze_yaw = yaw if self._head_gaze_sent is None else self._gaze_yaw + (yaw - self._gaze_yaw) * .55
        self._gaze_pitch = pitch if self._head_gaze_sent is None else self._gaze_pitch + (pitch - self._gaze_pitch) * .55
        angles = self._gaze_pitch, self._gaze_yaw
        if (time.monotonic() < self._head_gesture_until or
                self._head_gaze_sent is not None and max(abs(a - b) for a, b in zip(angles, self._head_gaze_sent)) < .04):
            return False
        self._head_gaze_sent = angles
        self.bridge._move_head(*angles, f"ocean-gaze-{revision}-{next(self._counter)}", 330)
        if log:
            logger.info("Arena host oriented toward speaker (%s %.1f degrees)", source, self._gaze_yaw * 57.3)
        return True

    def _cancel_follow(self, en: bool) -> None:
        if self._follow:
            self._follow.stop()
        self._enqueue(Priority.AUDIENCE, Cue("I've stopped following." if en else "好，我停下来了。", "none"))

    def _fresh_snapshot(self) -> dict | None:
        snapshot = self._snapshot
        return snapshot[1] if snapshot and time.monotonic() - snapshot[0] < 1.25 else None

    def _music_tick(self) -> None:
        with self._guard:
            snapshot = self._fresh_snapshot()
            phase = snapshot.get("match_state") if snapshot else None
            if self._stopped or self._closed.is_set():
                phase = "idle"
            self._music.tick(phase, speaking=self._clock is not None)

    def _can_follow(self) -> bool:
        snapshot = self._fresh_snapshot()
        return bool(snapshot and snapshot.get("match_state") in ("idle", "finished")
                    and not self._stopped and not self._cancel.is_set()
                    and self.bridge.loco_action == "RL_TROT")

    def _follow_block(self) -> str | None:
        snapshot = self._fresh_snapshot()
        if snapshot is None:
            return "我现在没收到场地状态，先留在原地。"
        if snapshot.get("match_state") not in ("idle", "finished"):
            return "场地正在用，我先留在解说席。"
        if self.bridge.loco_action != "RL_TROT":
            return "我还在驻足模式，先站在这里陪你。"
        if not self._can_follow():
            return "我现在需要留在解说席。"
        return None

    def _follow_velocity(self, vx: float, wz: float, permit=None) -> None:
        with self._guard:
            if (vx == 0 and wz == 0) or (self._can_follow() and (permit is None or permit())):
                self.bridge.host_velocity(vx, wz)

    def _voice(self, message) -> None:
        with self._guard:
            if self._direction:
                self._direction.observe_event(message)
            if self._clock:
                self._clock.feed(message)

    def _read_snapshot(self) -> dict:
        with self._http.open(self._arena_url, timeout=1.0) as response:
            snap = json.loads(response.read(128 * 1024))
        if not isinstance(snap, dict) or snap.get("type") != "arena_state":
            raise ValueError("Expected arena_state from the referee")
        return snap

    def _poll(self) -> None:
        previous = None
        while not self._closed.wait(0.32):
            try:
                snap = self._read_snapshot()
                self._snapshot = time.monotonic(), snap
                for cue in match_cues(previous, snap):
                    with self._guard:
                        self._events.append((time.monotonic(), cue.text))
                        self._enqueue(Priority.COMMENTARY, cue)
                with self._guard:
                    now = time.monotonic()
                    waiting_for_wake = self._partial_wake_at is not None and now - self._partial_wake_at < 8
                    if (self._head_gaze_sent is not None and not self._wake.active(now)
                            and not waiting_for_wake and self._turn is None):
                        self._gaze_revision += 1
                        self._gaze_yaw = 0.0
                        self._gaze_pitch = 0.0
                        self._head_gaze_sent = None
                        if not self._stopped and not (self._follow and self._follow.active):
                            self.bridge._move_head(0, 0, f"ocean-gaze-rest-{self._gaze_revision}", 440)
                previous = snap
            except (OSError, ValueError, TypeError, AttributeError):
                previous = None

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
                if priority == Priority.AUDIENCE and revision != self._audience_revision:
                    continue
                turn = self._turn = priority, threading.Event()
                cancel = turn[1]
            said = []
            try:
                cues = (item,) if isinstance(item, Cue) else self._answer(item, cancel)
                try:
                    for cue in cues:
                        if cancel.is_set():
                            break
                        if self._present(cue, cancel) and isinstance(item, str):
                            said.append(cue.text)
                finally:
                    if isinstance(cues, Iterator) and hasattr(cues, "close"):
                        cues.close()
            except Exception as exc:
                logger.warning("Arena host turn unavailable (%s)", type(exc).__name__)
            finally:
                with self._guard:
                    if self._turn is turn:
                        self._turn = None
                    if priority == Priority.AUDIENCE and not scope.is_set() and not cancel.is_set():
                        self._wake.reply_finished(time.monotonic())
                        if said and revision == self._audience_revision:
                            self._history.extend(({"role": "user", "content": item},
                                                  {"role": "assistant", "content": " ".join(said)}))

    def _camera_capture(self, cancel: threading.Event):
        if cancel.is_set() or not self._camera.service_is_ready():
            return None
        request = self._jpeg_service.Request()
        request.request = [self._jpeg_msg(channel_id=0, width=640, height=360, quality=78, undistort=False)]
        result = _result(self._camera.call_async(request), .75, cancel)
        if result is None or not result.response:
            return None
        image = result.response[0]
        valid = image.status == 0 and 4 <= len(image.data) <= 400_000 and bytes(image.data[:2]) == b"\xff\xd8"
        return image if valid else None

    def _camera_jpeg(self, cancel: threading.Event) -> bytes | None:
        frame = self._camera_capture(cancel)
        return bytes(frame.data) if frame is not None else None

    def _known_person(self, cancel: threading.Event) -> str | None:
        if not ROSTER.is_file() or not (MODELS / DETECTOR).is_file() or not (MODELS / RECOGNIZER).is_file():
            return None
        if self._roster is None:
            self._roster = FaceRoster()
        first = self._camera_jpeg(cancel)
        if not first or cancel.wait(.16):
            return None
        second = self._camera_jpeg(cancel)
        return self._roster.identify_pair(first, second) if second else None

    @staticmethod
    def _rules(text: str) -> tuple[Cue, ...]:
        return RULES_KO if korean(text) else RULES_EN if english(text) else RULES

    @staticmethod
    def _image_message(text: str, frame: bytes) -> list[dict]:
        return [
            {"type": "text", "text": text},
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(frame).decode()}},
        ]

    def _start_follow(self, text: str, cancel: threading.Event) -> str:
        en = english(text)
        if self._follow is None:
            return "My tracking camera is unavailable." if en else "我的跟随相机现在用不了。"
        if block := self._follow_block():
            return "I'll stay here at the host desk for now." if en else block
        with self._guard:
            if cancel.is_set() or self._stopped:
                return ""
            scope = self._cancel
            center_head = max(abs(self._gaze_pitch), abs(self._gaze_yaw)) > .12
            self._gaze_revision += 1
            self._gaze_yaw = 0.0
            self._gaze_pitch = 0.0
            self._head_gaze_sent = None
            if center_head:
                self.bridge._move_head(0, 0, f"ocean-follow-center-{self._gaze_revision}", 320)
        if center_head and cancel.wait(.37):
            return ""
        result = self._follow.start(scope)
        if cancel.is_set() or scope.is_set():
            self._follow.stop()
            return ""
        if en:
            return "I'll follow you, captain." if self._follow.active else "Stand clearly in front of me and ask again."
        return result

    def _gesture_allowed(self, gesture: str) -> bool:
        if gesture not in ("stand", "laydown", "turn"):
            return True
        snap = self._fresh_snapshot()
        return bool(snap and snap.get("match_state") in ("idle", "finished")
                    and not (self._follow and self._follow.active)
                    and (gesture != "turn" or self.bridge.loco_action == "RL_TROT"))

    def _run_tool(self, call: ToolCall, original: str, cancel: threading.Event) -> ToolResult:
        args = checked_args(call, original)
        if args is None or cancel.is_set() or self._stopped:
            return ToolResult("Request not authorized or the tool arguments are invalid.")
        name = call.name
        en = english(original)
        if name == "get_game_state":
            snapshot = self._fresh_snapshot()
            facts = status_line(snapshot, en=en)
            with self._guard:
                recent = [line for at, line in self._events if time.monotonic() - at < 25][-3:]
            cars = {}
            for car, slot in (snapshot or {}).get("cars", {}).items():
                pos = slot.get("pose") or {}
                cars[car] = {"player_mode": slot.get("control_mode"), "score": slot.get("score"),
                             "penalty": slot.get("penalty_state"), "position_m":
                                 {key: pos.get(key) for key in ("x", "y")} if pos.get("visible") else None}
            return ToolResult(json.dumps({"scoreboard": facts, "phase": (snapshot or {}).get("match_state"),
                                          "cars": cars, "remaining_trash": (snapshot or {}).get("trash_count"),
                                          "recent_events": recent}, ensure_ascii=False))
        if name == "get_game_rules":
            return ToolResult(" ".join(cue.text for cue in self._rules(original)))
        if name == "get_host_state":
            return ToolResult(json.dumps({"hosting": True, "following": bool(self._follow and self._follow.active),
                                          "loco_action": self.bridge.loco_action, "voice": self._voice_ready}))
        if name in ("look_at_scene", "scan_objects"):
            frame = self._camera_jpeg(cancel)
            if not frame:
                return ToolResult("The dog camera did not return a fresh frame.")
            if name == "look_at_scene":
                return ToolResult("Fresh dog camera image", image=frame)
            return ToolResult(self._follow.describe(frame) if self._follow else "Local object detector unavailable.")
        if name == "identify_speaker":
            person = self._known_person(cancel)
            return ToolResult(json.dumps({"captain": person}, ensure_ascii=False))
        if name == "play_gesture":
            action = args["gesture"]
            if not self._gesture_allowed(action):
                return ToolResult("Stay in place because the current arena or locomotion state is unsuitable.")
            if action == "look_at_speaker":
                with self._guard:
                    if not cancel.is_set():
                        self._request_gaze(time.monotonic())
                return ToolResult("Asked the vision and sound sensors to locate the current speaker.")
            return ToolResult("Gesture scheduled to accompany the next speech.", gesture=action)
        if name == "start_follow":
            return ToolResult(self._start_follow(original, cancel))
        if name == "stop_follow":
            if self._follow:
                self._follow.stop()
            return ToolResult("Following stopped.")
        return ToolResult(CAPABILITY_EN if en else CAPABILITY_LINE)

    def _answer(self, text: str, cancel: threading.Event) -> Iterable[Cue]:
        en = english(text)
        ko = korean(text)
        command = immediate_command(text)
        intent = speech_intent(text)
        facts = status_line(self._fresh_snapshot(), en=en)
        tools = select_tools(text, intent)
        compound = len(tools) > 1 and self.model is not None
        if intent == "capabilities":
            return (Cue(CAPABILITY_EN if en else CAPABILITY_LINE),)
        if command == "follow":
            return (Cue(self._start_follow(text, cancel), "none"),)
        if intent == "rules" and not compound:
            logger.info("Audience requested Blue Cycle rules")
            return self._rules(text)
        if intent == "score" and not (ko or compound or "哪" in text or "which " in text.lower()):
            return (Cue(facts, "nod", "think"),)
        if intent == "intro":
            return (INTRO_EN if en else INTRO,)
        if intent == "face" and not compound:
            name = self._known_person(cancel)
            if en:
                reply = f"Nice to see you, Captain {name}!" if name else "Hello, captain! I haven't learned your name yet."
            else:
                reply = f"嗨，{name}船长！大瓜认出你了。" if name else "你好呀，船长！我还没认出你的称呼。"
            return (Cue(reply, "nod", "welcome"),)
        if intent == "chat":
            for words, cue in (_DIRECT_EN if en else _DIRECT).items():
                key = speech_key(text)
                args = json.dumps({"gesture": cue.action})
                if (speech_key(words) in key and len(key) <= (34 if en else 14)
                        and not compound and checked_args(ToolCall("direct", "play_gesture", args), text) is not None):
                    if not self._gesture_allowed(cue.action):
                        return (Cue("I'll stay right here, captain." if en else "我现在先留在解说席。", "none"),)
                    return (cue,)
        request: str | list[dict] = text
        frame = None
        key = speech_key(text)
        if any(word in key for word in ("几个人", "有多少人", "howmanypeople", "countpeople")) and self._follow:
            local = self._run_tool(ToolCall("direct", "scan_objects", "{}"), text, cancel)
            if not en:
                return (Cue(local.data, "nod", "think"),)
            request = f"{text}\nOn-device object count: {local.data}"
            tools = []
        elif intent == "vision" and not any(t["function"]["name"] == "play_gesture" for t in tools):
            frame = self._camera_jpeg(cancel)
            if not frame:
                return (Cue("My camera missed that. Ask me again." if en else "我的眼睛刚才没拿到画面。再问我一次吧。", "droop", "concern"),)
            request = self._image_message(text, frame)
            tools = []
        messages = [{"role": "system", "content": HOST_SYSTEM + "裁判信息：" + facts +
                     "需要互动或新数据时可调用工具。仅在用户明确要求时安排动作。"}]
        with self._guard:
            messages.extend(self._history)
        messages.append({"role": "user", "content": request})
        return self._stream_answer(messages, text, intent, frame, cancel, tools)

    def _stream_answer(self, messages, text: str, intent: str, frame: bytes | None,
                       cancel: threading.Event, tools: list[dict]) -> Iterator[Cue]:
        said = []
        gesture = None
        tool_results = []
        if self.model and not cancel.is_set():
            offered = {tool["function"]["name"] for tool in tools}
            for tool_set in (tools, None) if tools else (None,):
                calls: list[ToolCall] = []
                with closing(self.model.stream_dialogue(messages, cancel, tools=tool_set)) as stream:
                    def deltas():
                        for event in stream:
                            if isinstance(event, str):
                                yield event
                            else:
                                calls.extend(event)

                    for line in speakable_segments(deltas()):
                        if cancel.is_set():
                            return
                        action = gesture or ("none" if said else ("scan" if frame else "nod"))
                        gesture = None
                        said.append(line)
                        yield Cue(line, action, "think")
                calls = [call for call in calls if call.name in offered][:3] if tool_set else []
                if not calls or cancel.is_set():
                    break
                messages.append({"role": "assistant", "content": "".join(said) or None,
                                 "tool_calls": [call.message() for call in calls]})
                for call in calls:
                    if cancel.is_set():
                        return
                    result = self._run_tool(call, text, cancel)
                    logger.info("Arena model tool executed: %s", call.name)
                    tool_results.append(result.data)
                    messages.append({"role": "tool", "tool_call_id": call.id, "content": result.data})
                    frame = result.image or frame
                    gesture = result.gesture or gesture
                if frame and any(call.name == "look_at_scene" for call in calls):
                    messages.append({"role": "user", "content": self._image_message("Camera frame for the earlier question.", frame)})
        if cancel.is_set():
            return
        if said:
            return
        if frame and self._follow and not (english(text) or korean(text)):
            detected = self._follow.describe(frame)
            if detected:
                yield Cue(detected, "scan", "think")
                return
        if gesture and tool_results:
            yield Cue("All right, captain." if english(text) else "收到，船长。", gesture)
            return
        if korean(text):
            reply = "잘 못 들었어요. 게임 규칙이나 점수를 물어보세요."
        elif english(text):
            reply = "I missed that. You can ask me for the rules or the score."
        else:
            reply = "大瓜刚才卡了半拍。你可以问我游戏规则或比分。"
        yield Cue(reply, "droop", "concern")

    def _present(self, cue: Cue, cancel: threading.Event) -> bool:
        req_id = f"ocean-host-{next(self._counter)}"
        clock = SpeechClock(cue.text, req_id)
        with self._guard:
            if cancel.is_set():
                return False
            self._clock = clock
            if self._turn and self._turn[0] == Priority.AUDIENCE:
                self._wake.reply_finished(time.monotonic())
            if self._input:
                self._input.discard()
            self._playback_requested_at = time.monotonic()
            self._spoken.append((clock.text, self._playback_requested_at))
            future = self.bridge.speak(cue.text, req_id)
        try:
            replied = _result(future, .65, cancel) if future else None
            if replied is None:
                if not cancel.is_set():
                    logger.warning("Vbot speech service did not acknowledge %s", req_id)
                return False
            if not replied.success:
                logger.warning("Vbot speech service declined %s (%s: %s)", req_id, replied.error_code, replied.message)
                return False
            # The native playback emits a start and completion notification.
            # The timeout also covers firmware revisions without those events.
            _wait(clock.started, cancel, .8)
            started_at = time.monotonic()
            emotion, rgb = _FACES.get(cue.expression, _FACES["welcome"])
            with self._guard:
                if cancel.is_set():
                    return False
                self.bridge.play_emotion(emotion, req_id + "-face")
                self.bridge.set_light(list(rgb), 2, req_id + "-light")
            self._motion(cue, req_id, cancel)
            duration = len(cue.text.split()) / 2.25 if english(cue.text) else len(cue.text) / 4.4
            deadline = min(19.0, max(3.5, duration + 1.6))
            _wait(clock.finished, cancel, max(0.0, deadline - (time.monotonic() - started_at)))
            return clock.started.is_set() and not cancel.is_set()
        finally:
            with self._guard:
                if self._clock is clock:
                    self._clock = None
                if clock.started.is_set():
                    self._spoken.append((clock.text, time.monotonic()))

    def _motion(self, cue: Cue, req_id: str, cancel: threading.Event) -> None:
        if self._follow and self._follow.active:
            return
        if cue.action in ("stand", "laydown"):
            with self._guard:
                if not cancel.is_set():
                    self.bridge.host_posture(cue.action, req_id + "-posture")
            return
        if cue.action == "turn":
            if self.bridge.loco_action == "RL_TROT":
                until = time.monotonic() + .58
                while time.monotonic() < until and not cancel.is_set():
                    with self._guard:
                        if cancel.is_set():
                            return
                        self.bridge.host_turn(.75)
                    cancel.wait(.05)
                with self._guard:
                    self.bridge.host_turn(0)
            return
        steps = _MOTIONS.get(cue.action, ())
        if steps:
            with self._guard:
                self._head_gesture_until = time.monotonic() + sum(step[2] for step in steps) / 1000 + .25
        for index, (pitch, yaw, duration) in enumerate(steps):
            with self._guard:
                if cancel.is_set():
                    return
                self.bridge._move_head(min(.20, max(-.32, pitch + self._gaze_pitch)),
                                       min(.66, max(-.66, yaw + self._gaze_yaw)),
                                       f"{req_id}-head-{index}", duration)
            if cancel.wait(duration / 1000):
                return
        if steps:
            with self._guard:
                if not cancel.is_set():
                    self.bridge._move_head(self._gaze_pitch, self._gaze_yaw, req_id + "-head-rest", 270)
