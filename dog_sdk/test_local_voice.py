import struct
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from local_voice import LocalVoice, QUEUE_LIMIT, SAMPLE_RATE, WAKE_WORDS, _StablePartial, _decode_frame


class Stream:
    def __init__(self):
        self.samples = []
        self.ready = False
        self.endpoint = False

    def accept_waveform(self, sample_rate, samples):
        self.samples.extend(float(sample) for sample in samples)
        self.ready = True


class Recognizer:
    def __init__(self):
        self.streams = []
        self.reset_count = 0
        self.blocked = threading.Event()
        self.release = threading.Event()
        self.release.set()

    def create_stream(self, hotwords):
        self.hotwords = hotwords
        stream = Stream()
        self.streams.append(stream)
        return stream

    def is_ready(self, stream):
        return stream.ready

    def decode_stream(self, stream):
        self.blocked.set()
        if not self.release.wait(2):
            raise RuntimeError("Test decoder was not released")
        stream.ready = False
        stream.endpoint = len(stream.samples) >= 2

    def is_endpoint(self, stream):
        return stream.endpoint

    def get_result(self, stream):
        return " HEY SIRI "

    def reset(self, stream):
        self.reset_count += 1
        stream.endpoint = False


class PartialRecognizer(Recognizer):
    hypotheses = ("HEY", "HEY SIR", "HEY SIRI", "HEY SIRI WAIT", "HEY SIRI WAIT")

    def decode_stream(self, stream):
        stream.ready = False
        stream.endpoint = len(stream.samples) == len(self.hypotheses)

    def get_result(self, stream):
        return self.hypotheses[len(stream.samples) - 1]


class Detector:
    def __init__(self):
        self.reset()

    def reset(self):
        self.samples = []
        self.front = None

    def accept_waveform(self, samples):
        self.samples.extend(float(sample) for sample in samples)
        if len(self.samples) >= 2:
            self.front = SimpleNamespace(samples=self.samples)
            self.samples = []

    def empty(self):
        return self.front is None

    def pop(self):
        self.front = None


class SenseRecognizer:
    def __init__(self):
        self.decoding = threading.Event()
        self.release = threading.Event()
        self.release.set()

    def create_stream(self):
        return Stream()

    def decode_stream(self, stream):
        self.decoding.set()
        if not self.release.wait(2):
            raise RuntimeError("Test SenseVoice decoder was not released")
        text = "오래된 질문" if stream.samples[0] > 0 else "경기 규칙을 알려 주세요"
        stream.result = SimpleNamespace(text=text)


class Node:
    def create_subscription(self, message, topic, callback, qos):
        self.topic = topic
        self.qos = qos
        self.receive = callback
        self.subscription = object()
        return self.subscription

    def destroy_subscription(self, subscription):
        self.destroyed = subscription


def frame(index, first=0, second=0, *, audio_format="pcm-s16"):
    return SimpleNamespace(
        number_of_channels=2,
        sample_rate=SAMPLE_RATE,
        format=audio_format,
        timestamp=SimpleNamespace(sec=1, nanosec=index * 62_500),
        data=struct.pack("<hh", first, second),
    )


class LocalVoiceTests(unittest.TestCase):
    def setUp(self):
        self.node = Node()
        self.recognizer = Recognizer()
        self.listening = True
        self.emitted = threading.Event()
        self.transcripts = []

    def receive(self, text):
        self.transcripts.append(text)
        self.emitted.set()

    def start(self, *, sense_voice=None, multilingual_listen=None, keep_streaming=None, on_partial=None):
        audio = SimpleNamespace(RawAudio=object)
        qos = SimpleNamespace(
            QoSProfile=SimpleNamespace, ReliabilityPolicy=SimpleNamespace(BEST_EFFORT=1)
        )
        with (
            patch.dict(sys.modules, {"foxglove_msgs.msg": audio, "rclpy.qos": qos}),
            patch("local_voice._new_recognizer", return_value=self.recognizer),
            patch("local_voice.SENSE_FILES", {}),
            patch("local_voice._new_sense_voice", return_value=(sense_voice, Detector())),
        ):
            self.voice = LocalVoice(
                self.node, self.receive, can_listen=lambda: self.listening,
                multilingual_listen=multilingual_listen, keep_streaming=keep_streaming, on_partial=on_partial,
            )
            if sense_voice is not None:
                with self.voice._condition:
                    self.assertTrue(self.voice._condition.wait_for(lambda: self.voice._detector is not None, 1))
        self.addCleanup(self.voice.close)
        self.addCleanup(self.recognizer.release.set)
        if sense_voice is not None:
            self.addCleanup(sense_voice.release.set)

    def test_emits_a_completed_utterance_from_the_first_mic(self):
        self.start()
        self.node.receive(frame(0, -32768, 123))
        self.node.receive(frame(1, 16384, 456))
        self.assertTrue(self.emitted.wait(1))
        self.assertEqual(self.transcripts, ["HEY SIRI"])
        np.testing.assert_array_equal(self.recognizer.streams[0].samples, [-1, 0.5])
        self.assertEqual(self.recognizer.hotwords, WAKE_WORDS)
        self.assertEqual(self.recognizer.reset_count, 1)
        self.assertEqual(self.node.topic, "/raw_audio_dump")
        self.assertEqual(self.node.qos.reliability, 1)
        self.voice.close()
        self.assertIs(self.node.destroyed, self.node.subscription)
        self.assertFalse(self.voice._thread.is_alive())

    def test_drops_partial_results_until_endpoint(self):
        stream = self.recognizer.create_stream(WAKE_WORDS)
        self.assertIsNone(_decode_frame(self.recognizer, stream, [0]))
        self.assertEqual(self.recognizer.reset_count, 0)
        self.assertEqual(_decode_frame(self.recognizer, stream, [0]), "HEY SIRI")
        self.assertEqual(self.recognizer.reset_count, 1)

    def test_partials_use_confirmed_whole_words_and_dedupe(self):
        partial = _StablePartial()
        self.assertIsNone(partial.update(""))
        self.assertIsNone(partial.update("HEY SIR"))
        self.assertEqual(partial.update("HEY SIRI"), "HEY")
        self.assertEqual(partial.update("Hey, Siri wait"), "Hey, Siri")
        self.assertIsNone(partial.update("Hey Siri"))
        self.assertIsNone(partial.update("Hey Siri"))
        partial.reset()
        self.assertIsNone(partial.update("大瓜大瓜"))
        self.assertEqual(partial.update("大瓜大瓜等一下"), "大瓜大瓜")

    def test_partial_wake_precedes_the_complete_transcript(self):
        self.recognizer = PartialRecognizer()
        partials = []
        wake = threading.Event()

        def partial(text):
            partials.append(text)
            if text == "HEY SIRI":
                wake.set()

        self.start(on_partial=partial)
        for index in range(4):
            self.node.receive(frame(index))
        self.assertTrue(wake.wait(1))
        self.assertEqual(partials, ["HEY", "HEY SIRI"])
        self.assertEqual(self.transcripts, [])
        self.node.receive(frame(4))
        self.assertTrue(self.emitted.wait(1))
        self.assertEqual(self.transcripts, ["HEY SIRI WAIT"])

    def test_idle_frames_do_not_confirm_an_unchanged_hypothesis(self):
        recognizer = Recognizer()
        stream = recognizer.create_stream(WAKE_WORDS)
        updates = []
        with patch.object(recognizer, "is_ready", return_value=False):
            self.assertIsNone(_decode_frame(recognizer, stream, [0], updates.append))
        self.assertEqual(updates, [])

    def test_discards_frames_received_before_mute_and_during_mute(self):
        self.start()
        self.recognizer.release.clear()
        self.node.receive(frame(0, 16384))
        self.assertTrue(self.recognizer.blocked.wait(1))
        self.node.receive(frame(1, 16384))
        self.listening = False
        self.node.receive(frame(2, 16384))
        self.listening = True
        self.node.receive(frame(3, -16384))
        self.node.receive(frame(4, -16384))
        self.recognizer.release.set()
        self.assertTrue(self.emitted.wait(1))
        self.assertEqual(self.recognizer.streams[0].samples, [0.5])
        self.assertEqual(self.recognizer.streams[1].samples, [-0.5, -0.5])
        self.assertEqual(self.transcripts, ["HEY SIRI"])

    def test_queue_overflow_restarts_decoding_with_newest_audio(self):
        self.start()
        self.recognizer.release.clear()
        self.node.receive(frame(0, 16384))
        self.assertTrue(self.recognizer.blocked.wait(1))
        for index in range(1, QUEUE_LIMIT + 1):
            self.node.receive(frame(index, 16384))
        self.node.receive(frame(QUEUE_LIMIT + 1, -16384))
        self.node.receive(frame(QUEUE_LIMIT + 2, -16384))
        self.recognizer.release.set()
        self.assertTrue(self.emitted.wait(1))
        self.assertEqual(self.recognizer.streams[0].samples, [0.5])
        self.assertEqual(self.recognizer.streams[1].samples, [-0.5, -0.5])
        self.assertEqual(self.transcripts, ["HEY SIRI"])

    def test_audio_gaps_and_incompatible_formats_invalidate_an_utterance(self):
        self.start()
        self.recognizer.release.clear()
        self.node.receive(frame(0, 16384))
        self.assertTrue(self.recognizer.blocked.wait(1))
        self.node.receive(frame(1, 16384, audio_format="opus"))
        self.node.receive(frame(2, 16384))
        self.node.receive(frame(4000, -16384))
        self.node.receive(frame(4001, -16384))
        self.recognizer.release.set()
        self.assertTrue(self.emitted.wait(1))
        self.assertEqual(self.recognizer.streams[0].samples, [0.5])
        self.assertEqual(self.recognizer.streams[1].samples, [-0.5, -0.5])

    def test_a_missing_microphone_packet_preserves_the_wake_prefix(self):
        self.start()
        self.node.receive(frame(0, 16384))
        self.assertTrue(self.recognizer.blocked.wait(1))
        self.node.receive(frame(513, 16384))
        self.assertTrue(self.emitted.wait(1))
        self.assertEqual(self.recognizer.streams[0].samples, [0.5, 0.5])


    def test_multilingual_followup_uses_completed_vad_segment(self):
        sense = SenseRecognizer()
        self.start(sense_voice=sense, multilingual_listen=lambda: True)
        self.node.receive(frame(0, -16384))
        self.node.receive(frame(1, -16384))
        self.assertTrue(self.emitted.wait(1))
        self.assertEqual(self.transcripts, ["경기 규칙을 알려 주세요"])

    def test_priority_transcript_uses_streaming_while_multilingual_is_open(self):
        sense = SenseRecognizer()
        self.start(sense_voice=sense, multilingual_listen=lambda: True,
                   keep_streaming=lambda text: text == "HEY SIRI")
        self.node.receive(frame(0, -16384))
        self.node.receive(frame(1, -16384))
        self.assertTrue(self.emitted.wait(1))
        self.assertEqual(self.transcripts, ["HEY SIRI"])
        self.assertFalse(sense.decoding.is_set())

    def test_mute_invalidates_a_multilingual_decode_in_progress(self):
        sense = SenseRecognizer()
        sense.release.clear()
        self.start(sense_voice=sense, multilingual_listen=lambda: True)
        self.node.receive(frame(0, 16384))
        self.node.receive(frame(1, 16384))
        self.assertTrue(sense.decoding.wait(1))
        self.listening = False
        self.node.receive(frame(2, 16384))
        self.listening = True
        self.node.receive(frame(3, -16384))
        self.node.receive(frame(4, -16384))
        sense.release.set()
        self.assertTrue(self.emitted.wait(1))
        self.assertEqual(self.transcripts, ["경기 규칙을 알려 주세요"])


if __name__ == "__main__":
    unittest.main()
