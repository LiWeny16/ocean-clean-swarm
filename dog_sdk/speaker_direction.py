"""Measure Vbot speaker bearings from calibrated native angles or microphone audio."""

from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

NATIVE_FILE = Path(__file__).resolve().with_name("speaker_direction.local.json")
PCM_FILE = NATIVE_FILE.with_name("speaker_pcm.local.json")
VOICE_AGE = 1.8
HEAD_SKEW = 0.18
AGREEMENT = math.radians(24)
FRAME_FORMAT = "pcm-s16"
SAMPLE_RATE = 16_000
FRAME_BYTES = 6 * 512 * 2
PAIRS = ((0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3))


def _wrap(radians: float) -> float:
    return math.atan2(math.sin(radians), math.cos(radians))


def _capture_time(stamp_ns: int, max_age: float) -> float | None:
    age = (time.time_ns() - stamp_ns) / 1e9
    if stamp_ns > 0 and -0.02 <= age <= max_age:
        return time.monotonic() - max(0., age)
    return None


@dataclass(frozen=True)
class Calibration:
    front_deg: float
    left_sign: int
    frame: str

    def __post_init__(self) -> None:
        if (not 0 <= self.front_deg < 360 or self.left_sign not in (-1, 1)
                or self.frame not in ("head_link", "base_link")):
            raise ValueError("Invalid Vbot DOA calibration")

    def yaw(self, angle_deg: float) -> float:
        return _wrap(math.radians(self.left_sign * (angle_deg - self.front_deg)))


@dataclass(frozen=True)
class Direction:
    yaw_rad: float
    confidence: float
    source: str
    captured: float


@dataclass(frozen=True)
class _Reading:
    angle_deg: int
    session: tuple[int, int]
    phase: str
    quality: float
    stamp_ns: int
    captured: float


def _reading(message) -> _Reading | None:
    if not message.has_aorta_header:
        return None
    ns = message.aorta_header.publish_stamp_ns
    captured = _capture_time(ns, VOICE_AGE)
    if captured is None:
        return None
    if message.payload_type == message.PAYLOAD_TYPE_WAKE_UP_EVENT:
        event = message.payload_wake_up_event
        if event.source != 0 or event.provider == 4 or not event.keyword or not 0.5 <= event.confidence <= 1.0:
            return None
        phase, quality = "wake", min(0.89, float(event.confidence))
    elif message.payload_type == message.PAYLOAD_TYPE_VAD_EVENT:
        event = message.payload_vad_event
        if event.provider == 4 or event.phase not in (1, 2, 3):
            return None
        phase, quality = str(event.phase), 0.65
    else:
        return None
    if not 0 <= event.doa_angle < 360:
        return None
    return _Reading(event.doa_angle, (message.session_id, message.generation), phase, quality, ns, captured)


def _heading_from_head(yaw: float, q: tuple[float, float, float, float]) -> float | None:
    x, y, z, w = q
    a, b = math.cos(yaw), math.sin(yaw)
    rx = (1. - 2. * (y*y + z*z)) * a + 2. * (x*y - w*z) * b
    ry = 2. * (x*y + w*z) * a + (1. - 2. * (x*x + z*z)) * b
    return math.atan2(ry, rx) if math.hypot(rx, ry) >= 0.8 else None


def _base_yaw(yaw: float, captured: float, poses) -> float | None:
    q = _nearby_pose(captured, poses)
    return _heading_from_head(yaw, q) if q is not None else None


def _nearby_pose(captured: float, poses):
    if poses:
        at, q = min(poses, key=lambda pose: abs(pose[0] - captured))
        if abs(at - captured) <= HEAD_SKEW:
            return q
    return None


def _pcm_frame(message) -> tuple[float, bytes] | None:
    if (message.format != FRAME_FORMAT or message.sample_rate != SAMPLE_RATE
            or message.number_of_channels != 6 or len(message.data) != FRAME_BYTES):
        return None
    stamp = message.timestamp
    # Use the middle of the 32 ms capture interval.
    ns = stamp.sec * 1_000_000_000 + stamp.nanosec
    captured = _capture_time(ns + 16_000_000, VOICE_AGE) if ns else None
    return (captured, bytes(message.data)) if captured is not None else None


def _lag_signature(audio: bytes, np):
    """Calibrate against channels 0–3 as delivered, without a channel-to-position assumption."""
    samples = np.frombuffer(audio, dtype="<i2").reshape(512, 6)[:, :4].astype(np.float32)
    samples -= samples.mean(axis=0)
    if min(np.sqrt(np.mean(samples ** 2, axis=0))) < 45 or np.abs(samples).max() >= 32_760:
        return None
    spectrum = np.fft.rfft(samples * np.hanning(512)[:, None], n=1024, axis=0)
    lags = []
    for left, right in PAIRS:
        cross = spectrum[:, left] * np.conj(spectrum[:, right])
        cross[:17] = 0
        cross[246:] = 0
        correlation = np.fft.irfft(cross / np.maximum(np.abs(cross), 1.e-8), n=4096)
        # 16 original samples is wider than the physical head aperture.
        crop = np.r_[correlation[-64:], correlation[:65]]
        peak = int(np.argmax(crop))
        if peak in (0, 128) or crop[peak] < 0.028:
            return None
        lags.append((peak - 64) / 4.0)
    ab, ac, ad, bc, bd, cd = lags
    if max(abs(ab + bc - ac), abs(ab + bd - ad), abs(ac + cd - ad)) > 1.25:
        return None
    return np.asarray(lags, dtype=np.float64)


@dataclass(frozen=True)
class PcmCalibration:
    yaws: tuple[float, float, float]
    signatures: tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...]]
    error: float

    def __post_init__(self):
        if (len(self.yaws) != 3 or not -0.80 <= self.yaws[0] <= -0.35
                or abs(self.yaws[1]) > 0.05 or not 0.35 <= self.yaws[2] <= 0.80
                or len(self.signatures) != 3 or not 0.28 <= self.error <= 0.9
                or any(len(row) != len(PAIRS) or any(not -16 < x < 16 for x in row)
                       for row in self.signatures)):
            raise ValueError("Invalid microphone calibration")

    def match(self, feature, templates, np) -> float | None:
        best = None
        for index in (0, 1):
            start, end = templates[index:index + 2]
            axis = end - start
            norm = float(axis @ axis)
            if norm < 0.4:
                continue
            position = float((feature - start) @ axis / norm)
            if not -0.14 <= position <= 1.14:
                continue
            t = min(1., max(0., position))
            residual = float(np.sqrt(np.mean((feature - (start + t * axis)) ** 2)))
            if residual <= self.error and (best is None or residual < best[0]):
                yaw = self.yaws[index] + t * (self.yaws[index + 1] - self.yaws[index])
                best = residual, yaw
        return best[1] if best is not None else None

    @classmethod
    def fit(cls, yaws, groups, np) -> PcmCalibration:
        if any(len(g) < 12 for g in groups):
            raise ValueError("Each calibration position needs more clean speech")
        held_out = [np.asarray(g)[1::2] for g in groups]
        templates = np.array([np.median(np.asarray(g)[::2], axis=0) for g in groups])
        spacing = min(np.sqrt(np.mean(np.diff(templates, axis=0) ** 2, axis=1)))
        variation = max(np.quantile(np.sqrt(np.mean((g - t) ** 2, axis=1)), 0.7)
                        for g, t in zip(held_out, templates))
        if spacing < 0.52 or variation > 0.75 or 2 * variation >= spacing:
            raise ValueError("Calibration positions overlap or lag estimates are noisy")
        calibration = cls(tuple(yaws), tuple(map(tuple, templates)),
                          float(min(0.9, max(0.28, variation * 1.35))))
        for expected, group in zip(yaws, held_out):
            good = sum(yaw is not None and abs(yaw - expected) <= 0.19
                       for yaw in (calibration.match(frame, templates, np) for frame in group))
            if good < 0.7 * len(group):
                raise ValueError("Calibration did not reproduce the three known directions")
        return calibration


def _read_profile(path: Path, constructor):
    if not path.is_file():
        return None
    try:
        return constructor(**json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, KeyError):
        logger.warning("Vbot speaker calibration is unavailable at %s", path)
        return None


class SpeakerDirection:
    """Use the host's voice events and opt-in calibrated PCM for base-frame yaw."""

    def __init__(self, node=None, *, calibration: Calibration | None = None) -> None:
        self._native = calibration or _read_profile(NATIVE_FILE, Calibration)
        self._pcm = _read_profile(PCM_FILE, PcmCalibration)
        self._guard = threading.Lock()
        self._samples: deque[_Reading] = deque(maxlen=30)
        self._poses = deque(maxlen=55)
        self._audio = deque(maxlen=64)
        uses_head = self._pcm or (self._native and self._native.frame == "head_link")
        if node is not None and uses_head:
            from rclpy.qos import QoSProfile, ReliabilityPolicy
            from tf2_msgs.msg import TFMessage

            qos = QoSProfile(depth=8, reliability=ReliabilityPolicy.BEST_EFFORT)
            node.create_subscription(TFMessage, "/tf", self._observe_head, qos)
            if self._pcm:
                from foxglove_msgs.msg import RawAudio

                node.create_subscription(RawAudio, "/raw_audio_dump", self.observe_audio, qos)

    def observe_event(self, message) -> None:
        if self._native is None or (reading := _reading(message)) is None:
            return
        with self._guard:
            if not any(s.stamp_ns == reading.stamp_ns and s.session == reading.session for s in self._samples):
                self._samples.append(reading)

    def observe_audio(self, message) -> None:
        if self._pcm and (frame := _pcm_frame(message)) is not None:
            with self._guard:
                self._audio.append(frame)

    def _observe_head(self, message) -> None:
        for tf in message.transforms:
            if tf.header.frame_id != "base_link" or tf.child_frame_id != "head_link":
                continue
            s, r = tf.header.stamp, tf.transform.rotation
            captured = _capture_time(s.sec * 1_000_000_000 + s.nanosec, VOICE_AGE)
            norm = math.hypot(r.x, r.y, r.z, r.w)
            if captured is not None and 0.99 <= norm <= 1.01:
                with self._guard:
                    self._poses.append((captured, (r.x / norm, r.y / norm, r.z / norm, r.w / norm)))

    def _native_angles(self, readings, poses):
        if self._native is None:
            return []
        candidates = []
        for reading in sorted(readings, key=lambda sample: sample.captured, reverse=True):
            yaw = self._native.yaw(reading.angle_deg)
            if self._native.frame == "head_link":
                yaw = _base_yaw(yaw, reading.captured, poses)
            if yaw is not None:
                candidates.append((reading, yaw))
        return candidates

    def _from_pcm(self, frames, poses) -> Direction | None:
        if not self._pcm or not frames or not poses:
            return None
        import numpy as np

        templates = np.asarray(self._pcm.signatures)
        angles = []
        for captured, audio in frames:
            feature = _lag_signature(audio, np)
            if feature is None:
                continue
            yaw = self._pcm.match(feature, templates, np)
            if yaw is not None and (base := _base_yaw(yaw, captured, poses)) is not None:
                angles.append((captured, base))
        if len(angles) < 6:
            return None
        origin = angles[-1][1]
        median = _wrap(origin + float(np.median([_wrap(yaw - origin) for _, yaw in angles])))
        consensus = [(at, yaw) for at, yaw in angles if abs(_wrap(yaw - median)) <= 0.21]
        if len(consensus) < max(6, 0.75 * len(angles)):
            return None
        confidence = min(0.89, len(consensus) / max(9, len(angles)))
        return Direction(median, confidence, "calibrated_pcm", consensus[-1][0])

    def estimate(self, *, at: float | None = None) -> Direction | None:
        """Return a consistent speaker bearing around the local wake time."""
        now = time.monotonic()
        at = now if at is None else at
        if not math.isfinite(at) or not -0.02 <= now - at <= VOICE_AGE:
            return None

        def current(captured):
            return 0 <= now - captured <= VOICE_AGE and -0.18 <= at - captured <= 1.4

        with self._guard:
            readings = [sample for sample in self._samples if current(sample.captured)]
            frames = [frame for frame in self._audio if current(frame[0])]
            poses = tuple(self._poses)
        angles = self._native_angles(readings, poses)
        if angles:
            reading, first = angles[0]
            if any(abs(_wrap(yaw - first)) > AGREEMENT for _, yaw in angles[1:]):
                return None
            for wake, yaw in angles:
                if wake.phase == "wake":
                    return Direction(yaw, wake.quality, "native_wake", wake.captured)
            if any(s.session == reading.session and s.phase != reading.phase for s, _ in angles[1:]):
                return Direction(first, reading.quality, "native_vad", reading.captured)
        return self._from_pcm(frames, poses)


def _run_cli(operation: str, seconds: int) -> None:
    import rclpy
    from rclpy.qos import QoSProfile, ReliabilityPolicy

    rclpy.init()
    node = rclpy.create_node("vbot_speaker_direction_probe")
    qos = QoSProfile(depth=12, reliability=ReliabilityPolicy.BEST_EFFORT)
    try:
        if operation == "probe":
            _probe(node, qos, seconds)
        else:
            _calibrate_pcm(node, qos)
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


def _probe(node, qos, seconds: int) -> None:
    import rclpy
    from aorta_msgs.msg import VoiceEvent

    count = 0

    def report(message):
        nonlocal count
        if message.payload_type == message.PAYLOAD_TYPE_WAKE_UP_EVENT:
            event = message.payload_wake_up_event
            print(f"wake degrees={event.doa_angle} source={event.source} confidence={event.confidence:.2f}", flush=True)
            count += 1
        elif message.payload_type == message.PAYLOAD_TYPE_VAD_EVENT:
            event = message.payload_vad_event
            print(f"vad degrees={event.doa_angle} phase={event.phase}", flush=True)
            count += 1

    node.create_subscription(VoiceEvent, "/voice/event", report, qos)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and rclpy.ok():
        rclpy.spin_once(node, timeout_sec=0.2)
    print(f"Observed {count} wake/VAD events.")


def _calibrate_pcm(node, qos) -> None:
    import numpy as np
    import rclpy
    from foxglove_msgs.msg import RawAudio
    from tf2_msgs.msg import TFMessage

    print("Keep Vbot's head centered and still. Stand about 1.5 m from its head.")
    yaws = tuple(math.radians(x) for x in (-35., 0., 35.))
    groups = []
    samples = []
    starts_at = 0.
    direction = SpeakerDirection()

    def capture(message):
        frame = _pcm_frame(message)
        if frame is None or frame[0] < starts_at:
            return
        pose = _nearby_pose(frame[0], direction._poses)
        if pose is not None and abs(pose[3]) >= 0.998 and (lags := _lag_signature(frame[1], np)) is not None:
            samples.append(lags)

    node.create_subscription(TFMessage, "/tf", direction._observe_head, qos)
    node.create_subscription(RawAudio, "/raw_audio_dump", capture, qos)
    for label in ("35° to Vbot's right", "straight ahead", "35° to Vbot's left"):
        input(f"Stand {label}. Press Enter, then speak continuously for about four seconds. ")
        samples = []
        starts_at = time.monotonic()
        deadline = starts_at + 4.
        while time.monotonic() < deadline and rclpy.ok():
            rclpy.spin_once(node, timeout_sec=0.12)
        groups.append(samples)
        print(f"Captured {len(samples)} usable frames.")
    profile = PcmCalibration.fit(yaws, groups, np)
    with tempfile.NamedTemporaryFile(mode="w", dir=PCM_FILE.parent, encoding="utf-8", delete=False) as file:
        json.dump(profile.__dict__, file)
        temporary = Path(file.name)
    try:
        os.replace(temporary, PCM_FILE)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"Calibration passed. Wrote {PCM_FILE}.")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["probe", "calibrate"])
    parser.add_argument("--seconds", type=int, choices=range(1, 61), metavar="1-60", default=15)
    args = parser.parse_args()
    _run_cli(args.operation, args.seconds)
