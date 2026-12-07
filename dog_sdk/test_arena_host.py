from __future__ import annotations

import itertools
import json
import queue
import tempfile
import threading
import time
import unittest
from collections import deque
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from arena_host import ArenaHost, Priority, SpeechClock, _matches_playback
from arena_music import ArenaMusic, FRAME_SAMPLES
from arena_presenter import AWAKE, AWAKE_EN, INTRO, RULES, Cue, WakeWord, match_cues, speakable_segments, status_line
from arena_tools import TOOLS, checked_args, select_tools
from model_commentary import ToolCall


class DialogueTests(unittest.TestCase):
    def test_wake_keeps_multiple_follow_ups_until_silence(self):
        voice = WakeWord()
        self.assertIsNone(voice.accept("今天天气怎么样", 1))
        self.assertIs(voice.accept("大瓜，大瓜！", 2), AWAKE)
        self.assertEqual(voice.accept("怎么玩", 9), "怎么玩")
        self.assertEqual(voice.accept("再讲一下危险区", 16), "再讲一下危险区")
        voice.reply_finished(30)
        self.assertTrue(voice.active(45))
        self.assertIsNone(voice.accept("你是谁", 49))
        self.assertEqual(voice.accept("hei siri, what can you see", 52), "what can you see")
        self.assertIs(voice.accept("HEY SIRIE", 55), AWAKE_EN)
        self.assertEqual(voice.accept("大头，大头！现在比分多少", 90), "现在比分多少")
        self.assertIs(voice.accept("打头大头", 95), AWAKE)
        self.assertIsNone(voice.accept("打头阵", 150))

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

    def test_live_scores_report_every_scoring_car_once(self):
        previous = {"match_state": "running", "elapsed_s": 1, "remaining_s": 90,
                    "cars": {"A1": {"control_mode": "ai", "score": 0},
                             "A4": {"control_mode": "human", "score": 1}}}
        updated = {**previous, "elapsed_s": 2, "cars": {
            "A1": {"control_mode": "ai", "score": 12},
            "A4": {"control_mode": "human", "score": 6, "bottle_cap_count": 1},
        }}
        cue, = match_cues(previous, updated)
        self.assertIn("地瓜1号得分，加12分，现在12分", cue.text)
        self.assertIn("地瓜4号回收瓶盖，加5分，现在6分", cue.text)
        self.assertEqual(match_cues(updated, updated), [])
        self.assertEqual(match_cues(None, updated), [])
        self.assertEqual(match_cues(updated, previous), [])
        self.assertEqual(match_cues({**previous, "match_state": "paused"}, updated), [])

    def test_recycle_announces_the_confirmed_zone_once(self):
        previous = {"match_state": "running", "cars": {"A2": {"score": 0, "recycle_awards": []}}}
        current = {"match_state": "running", "cars": {"A2": {"score": 4, "recycle_awards": [
            {"id": "T4", "trash_type": "bottle_cap", "zone": "B_bot", "points": 4}
        ]}}}
        cue, = match_cues(previous, current)
        self.assertIn("地瓜2号把瓶盖送到B区，加4分", cue.text)
        self.assertEqual(match_cues(current, current), [])

    def test_final_uses_official_rank_including_tiebreak_and_draw(self):
        rows = [{"car_id": "A1", "rank": 2, "score": 8}, {"car_id": "A3", "rank": 1, "score": 8}]
        final = {"match_state": "finished", "leaderboard": rows}
        self.assertEqual(status_line(final), "比赛结束！地瓜3号以8分夺冠！")
        rows[0]["rank"] = 1
        self.assertIn("地瓜1号、地瓜3号同积8分，并列第一", status_line(final))
        for row in rows:
            row["score"] = 0
        self.assertIn("没有得分", status_line(final))
        self.assertIn("等待裁判", status_line({"match_state": "finished"}))

    def test_clock_and_score_use_referee_state(self):
        snap = {"match_state": "running", "elapsed_s": 59, "remaining_s": 41,
                "cars": {"A2": {"score": 4}}, "leaderboard": [{"rank": 1, "car_id": "A2", "score": 4}]}
        cue, = match_cues(snap, {**snap, "elapsed_s": 60, "remaining_s": 40})
        self.assertIn("还有40秒", cue.text)
        self.assertIn("地瓜2号以4分领先", cue.text)
        self.assertEqual(match_cues({**snap, "remaining_s": 15}, {**snap, "remaining_s": 14}), [])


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

def test_host():
    host = ArenaHost.__new__(ArenaHost)
    host._guard = threading.RLock()
    host._closed = threading.Event()
    host._cancel = threading.Event()
    host._turn = None
    host._stopped = False
    host._snapshot = None
    host._refresh = threading.Event()
    host._phase_hint = None
    host._latched = False
    host._clock = None
    host._music = None
    host._playback_requested_at = 0.0
    host._wake = WakeWord()
    host._counter = itertools.count()
    host._jobs = queue.PriorityQueue()
    host._spoken = deque(maxlen=5)
    host._heard = ("", 0)
    host._audience_revision = 0
    host._input = None
    host.bridge = Mock()
    host._control = Mock()
    host._control_msg = SimpleNamespace(Request=lambda data: data)
    return host


class HostControlTests(unittest.TestCase):
    def test_speaker_follows_live_phase_and_yields_to_speech_and_estop(self):
        host = test_host()
        frames = []
        host._music = ArenaMusic(lambda seq, frame: frames.append((seq, frame)))
        def tick(phase, age=0):
            host._snapshot = time.monotonic() - age, {"match_state": phase}
            host._music_tick()
        tick("idle")
        tick("preparing")
        tick("running")
        self.assertEqual(len(frames), 1)
        first = frames[0][1]
        self.assertEqual(len(first), FRAME_SAMPLES)
        self.assertTrue(any(first))
        host._clock = SpeechClock("地瓜2号加4分", "score")
        tick("running")
        host._clock = None
        tick("paused")
        tick("running", age=3)
        self.assertEqual(len(frames), 1)
        tick("running")
        self.assertNotEqual(frames[1][1], first)
        host._stopped = True
        tick("running")
        host._stopped = False
        tick("finished")
        self.assertEqual(len(frames), 2)
        tick("running")
        self.assertEqual(frames[-1], (2, first))

    def test_local_wake_uses_the_speaker_even_when_native_speech_is_busy(self):
        from array import array
        host = test_host()
        frames = []
        host._music = ArenaMusic(lambda seq, samples: frames.append(samples))
        self.assertGreater(max(host._music.wake_prompt), 1000)
        host._music.wake_prompt = array("h", [100]) * (FRAME_SAMPLES + 24)
        self.assertTrue(host._present(AWAKE, threading.Event()))
        self.assertEqual([len(frame) for frame in frames], [FRAME_SAMPLES, 24])
        host.bridge.speak.assert_not_called()
        host._stopped = True
        self.assertFalse(host._present(AWAKE, threading.Event()))
        self.assertEqual(len(frames), 2)

    def test_last_three_seconds_sound_once_per_referee_second(self):
        tones, baseline = [], []
        speaker = ArenaMusic(lambda seq, frame: tones.append(frame))
        plain = ArenaMusic(lambda seq, frame: baseline.append(frame))
        for second in (4.1, 3.4, 2.9, 2.9, 2.9, 2.9, 2.9, 2.9, 2.9, 1.9, .9):
            speaker.tick("running", False, remaining_s=second)
            plain.tick("running", False)
        self.assertEqual(tones[:2], baseline[:2])
        self.assertNotEqual(tones[2], baseline[2])
        self.assertEqual(tones[8], baseline[8])
        self.assertNotEqual(tones[-1], baseline[-1])
        speaker.tick("paused", False, remaining_s=.8)
        speaker.tick("finished", False, remaining_s=0)
        self.assertEqual(len(tones), len(baseline))

    def test_reconnect_restores_host_audio_without_unlocking_the_chassis(self):
        host = test_host()
        host._control.call_async.side_effect = AssertionError("Chassis interlock is independent")
        host.control("hold")
        self.assertTrue(host.control("sync"))
        self.assertFalse(host._stopped)
        host._latched = host._stopped = True
        self.assertFalse(host.control("sync"))
        with tempfile.TemporaryDirectory() as folder, patch("arena_host.LATCH", Path(folder) / "latch"):
            self.assertTrue(host.control("resume"))
        host._hear("打头大头")
        self.assertEqual(host._jobs.get_nowait()[-1], AWAKE)
        host._control.call_async.assert_not_called()

    def test_native_wake_and_microphone_transcript_acknowledge_one_call(self):
        host = test_host()
        def native(word):
            host._voice(SimpleNamespace(payload_type=1, payload_wake_up_event=SimpleNamespace(keyword=word)))
        native("陌生词")
        self.assertTrue(host._jobs.empty())
        native("大头大头")
        host._hear("打头大头")
        self.assertEqual(host._jobs.get_nowait()[-1], AWAKE)
        self.assertTrue(host._jobs.empty())
        self.assertEqual(host._answer("跟我走"), (INTRO,))
        host.bridge.host_velocity.assert_not_called()

    def test_native_speech_prepares_then_starts_and_can_be_stopped_between(self):
        for stop in (False, True):
            host = test_host()
            cancel = threading.Event()
            def respond(text, req_id, *, pre_check=False):
                future = Future()
                future.set_result(SimpleNamespace(success=True))
                if pre_check and stop:
                    cancel.set()
                if not pre_check:
                    host._clock.started.set()
                    host._clock.finished.set()
                return future
            host.bridge.speak.side_effect = respond
            self.assertEqual(host._present(AWAKE, cancel), not stop)
            expected = [call(AWAKE.text, "ocean-host-0", pre_check=True)]
            if not stop:
                expected.append(call(AWAKE.text, "ocean-host-0", pre_check=False))
            self.assertEqual(host.bridge.speak.call_args_list, expected)
            host.bridge.host_posture.assert_not_called()
            host.bridge._move_head.assert_not_called()

    def test_direct_rules_question_uses_official_sorting_rules(self):
        host = test_host()
        host._hear("这个游戏怎么玩")
        question = host._jobs.get_nowait()[-1]
        self.assertEqual(tuple(host._answer(question)), RULES)
        map_path = Path(__file__).resolve().parents[1] / "board/config/maps/blue_cycle.json"
        rules = json.loads(map_path.read_text(encoding="utf-8"))
        text = "".join(c.text for c in RULES)
        labels = {"foam": "泡沫进绿色区", "bottle_cap": "瓶盖进红色区", "fishing_net": "渔网进紫色区"}
        for zone in rules["scoring_zones"]:
            self.assertIn(f"{labels[zone['trash_type']]}得{zone['score']}分", text)
        host._hear("退出主持人模式")
        host._jobs.get_nowait()
        self.assertNotIn("set_host_mode", TOOLS)

    def test_game_questions_use_the_relevant_rule_or_confirmed_car_result(self):
        host = test_host()
        host._hear("地瓜的规则")
        self.assertEqual(host._answer(host._jobs.get_nowait()[-1]), RULES)
        host._wake.reset()
        for query, detail in (
            ("渔网送到哪儿", "紫色区得6分"),
            ("瓶盖几分", "红色区得4分"),
            ("绿色区放什么", "泡沫送进绿色区得2分"),
            ("紫色区几分", "渔网送进紫色区得6分"),
            ("红灯罚停多久", "罚停三秒"),
            ("同分怎么办", "正确回收的件数"),
        ):
            host._hear(query)
            answer, = host._answer(host._jobs.get_nowait()[-1])
            self.assertIn(detail, answer.text)
        host._observe_match({"match_state": "finished", "leaderboard": [
            {"car_id": "A3", "rank": 1, "score": 12}, {"car_id": "A2", "rank": 2, "score": 8}]})
        host._wake.reset()
        host._hear("地瓜二号现在多少分")
        self.assertEqual(host._answer(host._jobs.get_nowait()[-1])[0].text, "地瓜2号8分，排名第2。")
        host._hear("他说明天会下雨")
        self.assertTrue(host._jobs.empty())

    def test_rules_cue_performs_synchronized_head_and_light_choreography(self):
        host = test_host()
        cancel = threading.Event()

        def respond(text, req_id, *, pre_check=False):
            future = Future()
            future.set_result(SimpleNamespace(success=True))
            if not pre_check:
                host._clock.started.set()
                host._clock.finished.set()
            return future

        host.bridge.speak.side_effect = respond
        host.bridge.loco_action = "RL_TROT"
        self.assertTrue(host._present(RULES[1], cancel))
        self.assertGreaterEqual(host.bridge._move_head.call_count, 4)
        light_rgbs = [call_args.args[0] for call_args in host.bridge.set_light.call_args_list]
        self.assertIn([0, 230, 90], light_rgbs)
        self.assertIn([255, 50, 60], light_rgbs)
        self.assertIn([175, 70, 255], light_rgbs)
        host.bridge.host_turn.assert_not_called()

        self.assertTrue(host._present(RULES[3], cancel))
        self.assertIn(call(0.55), host.bridge.host_turn.call_args_list)
        self.assertEqual(host.bridge.host_turn.call_args_list[-1], call(0.0))

    def test_car_selection_cheer_react_speaks_and_dances(self):
        host = test_host()
        host.react({"event": "cheer", "text": "地瓜1号来啦！加入环保战斗！", "motion": "cheer_wiggle"})
        priority, _, _, _, _, cue = host._jobs.get_nowait()
        self.assertEqual(priority, Priority.EVENT)
        self.assertIn("地瓜1号来啦", cue.text)
        self.assertEqual(cue.action, "cheer_wiggle")
        self.assertEqual(cue.expression, "cheer")

    def test_continuous_demo_skips_countdown_cues_and_status_timer(self):
        snap = {
            "match_state": "running",
            "continuous_demo": True,
            "elapsed_s": 25.0,
            "remaining_s": 0.0,
            "cars": {"A1": {"online": True, "score": 4}},
            "leaderboard": [{"rank": 1, "car_id": "A1", "score": 4}],
        }
        self.assertIn("演示进行中", status_line(snap))
        prev = {**snap, "elapsed_s": 24.0, "remaining_s": 16.0}
        self.assertEqual(match_cues(prev, snap), [])
        self.assertEqual(match_cues({**snap, "elapsed_s": 29.0}, {**snap, "elapsed_s": 30.0}), [])

    def test_phase_voice_requires_a_referee_transition_and_only_announces_it_once(self):
        host = test_host()
        host._observe_match({"match_state": "idle"})
        host.react({"event": "welcome"})
        host._observe_match({"match_state": "idle"})
        self.assertTrue(host._jobs.empty())
        host._observe_match({"match_state": "running"})
        self.assertIn("开赛", host._jobs.get_nowait()[-1].text)
        host.react({"event": "welcome"})
        host.react({"event": "cheer"})
        host._observe_match({"match_state": "running"})
        self.assertTrue(host._jobs.empty())
        host._observe_match({"match_state": "paused"})
        self.assertIn("暂停", host._jobs.get_nowait()[-1].text)
        host._observe_match({"match_state": "running"})
        self.assertIn("继续", host._jobs.get_nowait()[-1].text)
        host._jobs = queue.PriorityQueue(maxsize=1)
        host._enqueue(Priority.COMMENTARY, Cue("还有十五秒"))
        host.react({"event": "victory", "text": "旧比分"})
        snap = {"match_state": "finished", "leaderboard": [{"rank": 1, "car_id": "A2", "score": 10}]}
        host._observe_match(snap)
        job = host._jobs.get_nowait()
        self.assertEqual(job[0], Priority.MATCH)
        self.assertIn("地瓜2号以10分夺冠", job[-1].text)
        host.react({"event": "victory"})
        host._observe_match(snap)
        self.assertTrue(host._jobs.empty())
        host._stopped = True
        host._hear("这个游戏怎么玩")
        host._observe_match({"match_state": "idle"})
        host._observe_match({"match_state": "running"})
        self.assertTrue(host._jobs.empty())

    def test_repeated_wake_name_keeps_the_actual_question(self):
        host = test_host()
        host._hear("大瓜，大瓜，大瓜")
        self.assertEqual(host._jobs.get_nowait()[-1], AWAKE)
        host._hear("大头，大头，大头，瓶盖几分")
        self.assertEqual(host._jobs.get_nowait()[-1], "瓶盖几分")

    def test_partial_barges_in_then_final_opens_conversation(self):
        host = test_host()
        cancel = threading.Event()
        host._turn = Priority.COMMENTARY, cancel
        host._hear_partial("大瓜大瓜")
        self.assertTrue(cancel.is_set())
        host.bridge.interrupt_host_output.assert_called_once()
        host._hear("大瓜大瓜，怎么计分")
        self.assertEqual(host._jobs.get_nowait()[-1], "怎么计分")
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
        host._control.call_async.assert_called_once_with(False)
        host.bridge.stop_host_outputs.assert_called_once()
