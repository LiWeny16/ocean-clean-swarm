from __future__ import annotations

import itertools
import queue
import tempfile
import threading
import unittest
from collections import deque
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from arena_host import ArenaHost, Priority, SpeechClock, _matches_playback
from arena_presenter import AWAKE, AWAKE_EN, Cue, WakeWord, match_cues, speakable_segments
from arena_tools import TOOLS, checked_args, select_tools
from model_commentary import ToolCall


class DialogueTests(unittest.TestCase):
    def test_wake_keeps_multiple_follow_ups_until_silence(self):
        voice = WakeWord()
        self.assertIsNone(voice.accept("什么规则", 1))
        self.assertIs(voice.accept("大瓜，大瓜！", 2), AWAKE)
        self.assertEqual(voice.accept("怎么玩", 9), "怎么玩")
        self.assertEqual(voice.accept("再讲一下危险区", 16), "再讲一下危险区")
        voice.reply_finished(30)
        self.assertTrue(voice.active(45))
        self.assertIsNone(voice.accept("你是谁", 49))
        self.assertEqual(voice.accept("hei siri, what can you see", 52), "what can you see")
        self.assertIs(voice.accept("HEY SIRIE", 55), AWAKE_EN)

    def test_stream_flushes_a_clause_without_waiting_for_next(self):
        finished = threading.Event()

        def source():
            yield "Score is five."
            self.assertTrue(finished.is_set())
            yield " Great job!"

        segments = speakable_segments(source())
        self.assertEqual(next(segments), "Score is five.")
        finished.set()
        self.assertEqual(list(segments), ["Great job!"])

    def test_playback_completion_only_releases_started_session(self):
        clock = SpeechClock("大瓜上线。", "fixture")
        clock.feed(SimpleNamespace(payload_type=15, session_id=3,
                                   payload_machine_language_event=SimpleNamespace(req_id="fixture")))
        clock.feed(SimpleNamespace(payload_type=13, session_id=3))
        self.assertFalse(clock.finished.is_set())
        clock.feed(SimpleNamespace(payload_type=4, session_id=3,
                                   payload_tts_start_event=SimpleNamespace(text="大瓜上线。")))
        clock.feed(SimpleNamespace(payload_type=13, session_id=4))
        self.assertFalse(clock.finished.is_set())
        clock.feed(SimpleNamespace(payload_type=13, session_id=3))
        self.assertTrue(clock.finished.is_set())

    def test_only_referee_confirmed_human_score_triggers_commentary(self):
        previous = {"match_state": "running", "elapsed_s": 1, "remaining_s": 90,
                    "cars": {"A1": {"control_mode": "ai", "score": 0},
                             "A4": {"control_mode": "human", "score": 1}}}
        updated = {**previous, "elapsed_s": 2, "cars": {
            "A1": {"control_mode": "ai", "score": 12},
            "A4": {"control_mode": "human", "score": 6, "bottle_cap_count": 1},
        }}
        cue, = match_cues(previous, updated)
        self.assertIn("地瓜4号回收瓶盖，加5分", cue.text)
        self.assertEqual(match_cues(updated, updated), [])


class ToolTests(unittest.TestCase):
    def test_schema_and_user_intent_limit_physical_actions(self):
        stand = ToolCall("1", "play_gesture", '{"gesture":"stand"}')
        self.assertIsNotNone(checked_args(stand, "请站起来"))
        self.assertIsNone(checked_args(stand, "不用站起来"))
        self.assertIsNone(checked_args(ToolCall("2", "start_follow", "{}"), "说说怎么跟随别人"))
        self.assertIsNone(checked_args(ToolCall("3", "set_host_mode", '{"enabled":false}'), "进入主持人模式"))
        self.assertIsNone(checked_args(ToolCall("4", "start_follow", '{"anything":1}'), "跟着我"))
        self.assertEqual(select_tools("Tell me a joke", "chat"), [])
        self.assertEqual(len(select_tools("nod and tell me the score", "score")), 2)

    def test_tool_result_reenters_the_same_streaming_turn(self):
        host = test_host()
        called = ToolCall("t1", "get_game_state", "{}")
        transcript = []

        def dialogue(messages, cancel, *, tools):
            transcript.append((list(messages), tools))
            if tools:
                yield (called,)
            else:
                yield "黄队领先。"

        host.model.stream_dialogue.side_effect = dialogue
        host._run_tool = Mock(return_value=SimpleNamespace(data="黄队10分", image=None, gesture=None))
        messages = [{"role": "user", "content": "谁领先"}]
        result = list(host._stream_answer(messages, "谁领先", "score", None, threading.Event(),
                                          [TOOLS["get_game_state"]]))
        self.assertEqual([cue.text for cue in result], ["黄队领先。"])
        self.assertEqual(transcript[1][0][-1], {"role": "tool", "tool_call_id": "t1", "content": "黄队10分"})


def test_host():
    host = ArenaHost.__new__(ArenaHost)
    host._guard = threading.RLock()
    host._closed = threading.Event()
    host._cancel = threading.Event()
    host._turn = None
    host._voice_ready = True
    host._stopped = False
    host._host_enabled = True
    host._stop_generation = 0
    host._latched = False
    host._inhibited = False
    host._clock = None
    host._playback_requested_at = 0.0
    host._wake = WakeWord()
    host._counter = itertools.count()
    host._jobs = queue.PriorityQueue()
    host._history = deque(maxlen=6)
    host._spoken = deque(maxlen=5)
    host._events = deque(maxlen=8)
    host._heard = ("", 0)
    host._audience_revision = 0
    host._gaze_revision = 0
    host._gaze_yaw = 0.0
    host._gaze_pitch = 0.0
    host._head_gaze_sent = None
    host._head_gesture_until = 0.0
    host._partial_wake_at = None
    host._input = None
    host._follow = Mock()
    host._follow.active = False
    host._request_gaze = Mock()
    host.bridge = Mock()
    host.model = Mock()
    return host


class HostControlTests(unittest.TestCase):
    def test_partial_barges_in_then_final_opens_conversation(self):
        host = test_host()
        cancel = threading.Event()
        host._turn = Priority.COMMENTARY, cancel
        host._hear_partial("大瓜大瓜")
        self.assertTrue(cancel.is_set())
        host.bridge.interrupt_host_output.assert_called_once()
        host._request_gaze.assert_called_once()
        host._hear("大瓜大瓜，怎么计分")
        self.assertEqual(host._jobs.get_nowait()[-1], "怎么计分")
        host._request_gaze.assert_called_once()
        host._hear("再告诉我比分")
        self.assertEqual(host._jobs.get_nowait()[-1], "再告诉我比分")

    def test_echo_does_not_interrupt_speech(self):
        import time
        host = test_host()
        cancel = threading.Event()
        host._turn = Priority.AUDIENCE, cancel
        host._wake.open(time.monotonic())
        host._spoken.append(("船长还有十秒", time.monotonic()))
        host._hear_partial("还有十秒")
        self.assertFalse(cancel.is_set())
        host._hear_partial("等一下")
        self.assertTrue(cancel.is_set())

    def test_playback_echo_can_contain_recognition_errors(self):
        self.assertTrue(_matches_playback("还没有开始比赛", "比赛还没有开始，裁判等船长就位".replace("，", "")))
        self.assertFalse(_matches_playback("你现在能帮我看看", "比赛还没有开始裁判等船长就位"))

    def test_estop_persists_and_invalidates_pending_work(self):
        host = test_host()
        cancel = threading.Event()
        host._turn = Priority.AUDIENCE, cancel
        host._enqueue(Priority.AUDIENCE, Cue("准备播报"))
        host._control = Mock()
        host._control_msg = SimpleNamespace(Request=lambda data: data)
        future = Future()
        future.set_result(SimpleNamespace(success=True))
        host._control.call_async.return_value = future
        with tempfile.TemporaryDirectory() as directory:
            latch = Path(directory) / "estop"
            with patch("arena_host.LATCH", latch):
                self.assertFalse(host.control("stop"))
                self.assertTrue(latch.is_file())
                self.assertTrue(cancel.is_set())
                self.assertTrue(host._jobs.empty())
                self.assertFalse(host.control("sync"))
                self.assertTrue(host.control("resume"))
                self.assertFalse(latch.exists())
        host._follow.stop.assert_called_once()
        host.bridge.stop_host_outputs.assert_called_once()
