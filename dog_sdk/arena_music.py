"""Stream the arena's instrumental loop to the Vbot speaker in short PCM frames."""

from __future__ import annotations

import math
import sys
import wave
from array import array
from collections.abc import Callable
from pathlib import Path

THEME = Path(__file__).with_name("arena_theme.wav")
WAKE_CLIP = THEME.with_name("arena_wake.wav")
SAMPLE_RATE = 16_000
FRAME_SAMPLES = 320
FRAME_SECONDS = FRAME_SAMPLES / SAMPLE_RATE


def _read_pcm(path: Path) -> array:
    try:
        with wave.open(str(path), "rb") as wav:
            if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (SAMPLE_RATE, 1, 2):
                raise ValueError(f"{path.name} requires 16 kHz mono PCM16")
            samples = array("h", wav.readframes(wav.getnframes()))
    except (EOFError, wave.Error) as exc:
        raise ValueError(f"Invalid audio file {path.name}") from exc
    if len(samples) < FRAME_SAMPLES:
        raise ValueError(f"Audio file {path.name} is too short")
    if sys.byteorder != "little":
        samples.byteswap()
    return samples


class ArenaMusic:
    def __init__(self, publish: Callable[[int, array], None], theme: Path = THEME):
        self._samples = _read_pcm(theme)
        self.wake_prompt = _read_pcm(WAKE_CLIP)
        self._publish = publish
        self._offset = 0
        self._sequence = 0
        self._last_second: int | None = None
        self._beep_offset = 0
        self._beep = array("h")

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

    def play_frame(self, samples: array) -> None:
        self._publish(self._sequence, samples)
        self._sequence = (self._sequence + 1) % (2**32)

    def tick(self, phase: str | None, speaking: bool, *, remaining_s: float | None = None) -> None:
        if phase in ("idle", "finished"):
            self._offset = 0
            self._last_second = None
        if phase != "running" or speaking:
            self._beep = array("h")
            return
        second = math.ceil(remaining_s) if remaining_s is not None else None
        if second != self._last_second:
            self._last_second = second
            self._beep_offset = 0
            self._beep = array("h")
            if second in (1, 2, 3):
                frequency = {3: 622, 2: 740, 1: 932}[second]
                length = 6 * FRAME_SAMPLES
                self._beep = array("h", (round(5000 * math.sin(2 * math.pi * frequency * i / SAMPLE_RATE)
                                               * math.sin(math.pi * i / length)) for i in range(length)))
        end = self._offset + FRAME_SAMPLES
        samples = self._samples[self._offset:end]
        if len(samples) < FRAME_SAMPLES:
            samples.extend(self._samples[:FRAME_SAMPLES - len(samples)])
        if self._beep_offset < len(self._beep):
            for i, tone in enumerate(self._beep[self._beep_offset:self._beep_offset + FRAME_SAMPLES]):
                samples[i] = samples[i] // 2 + tone
            self._beep_offset += FRAME_SAMPLES
        self.play_frame(samples)
        self._offset = end % len(self._samples)
