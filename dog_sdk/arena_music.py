"""Stream the arena's instrumental loop to the Vbot speaker in short PCM frames."""

from __future__ import annotations

import sys
import wave
from array import array
from collections.abc import Callable
from pathlib import Path

THEME = Path(__file__).with_name("arena_theme.wav")
SAMPLE_RATE = 16_000
FRAME_SAMPLES = 320
FRAME_SECONDS = FRAME_SAMPLES / SAMPLE_RATE


class ArenaMusic:
    def __init__(self, publish: Callable[[int, array], None], theme: Path = THEME):
        try:
            with wave.open(str(theme), "rb") as wav:
                if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (SAMPLE_RATE, 1, 2):
                    raise ValueError("Arena music requires 16 kHz mono PCM16")
                self._samples = array("h", wav.readframes(wav.getnframes()))
        except (EOFError, wave.Error) as exc:
            raise ValueError("Invalid arena music WAV") from exc
        if len(self._samples) < FRAME_SAMPLES:
            raise ValueError("Arena music is shorter than one playback frame")
        if sys.byteorder != "little":
            self._samples.byteswap()
        self._publish = publish
        self._offset = 0
        self._sequence = 0

    @classmethod
    def on_robot(cls, node):
        from aorta_msgs.msg import PcmPlayback
        from rclpy.duration import Duration
        from rclpy.qos import LivelinessPolicy, QoSProfile, ReliabilityPolicy

        # Match the Aorta bridge's deadline and liveliness contract on /audio/play_pcm.
        lease = Duration(nanoseconds=100_000_000)
        qos = QoSProfile(depth=2, reliability=ReliabilityPolicy.RELIABLE,
                         deadline=lease, lifespan=lease, liveliness=LivelinessPolicy.MANUAL_BY_TOPIC,
                         liveliness_lease_duration=lease)
        output = node.create_publisher(PcmPlayback, "/audio/play_pcm", qos)

        def publish(sequence: int, samples: array) -> None:
            msg = PcmPlayback(frame_sequence=sequence, sample_rate=SAMPLE_RATE,
                              bit_depth=16, num_channels=1, num_samples=len(samples))
            msg.audio_data = samples
            output.publish(msg)

        return cls(publish)

    def tick(self, phase: str | None, speaking: bool) -> None:
        if phase in ("idle", "finished"):
            self._offset = 0
        if phase != "running" or speaking:
            return
        end = self._offset + FRAME_SAMPLES
        samples = self._samples[self._offset:end]
        if len(samples) < FRAME_SAMPLES:
            samples.extend(self._samples[:FRAME_SAMPLES - len(samples)])
        self._publish(self._sequence, samples)
        self._sequence = (self._sequence + 1) % (2**32)
        self._offset = end % len(self._samples)
