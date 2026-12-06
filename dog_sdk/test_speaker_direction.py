import math
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from speaker_direction import Calibration, PcmCalibration, SpeakerDirection, _lag_signature
from vision_follow import CAMERA, Detection, Stamp, VisionFollow

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = np = None


def event(angle, *, phase=None, source=0, age=0.07, session=2):
    return SimpleNamespace(
        has_aorta_header=True,
        aorta_header=SimpleNamespace(publish_stamp_ns=time.time_ns() - int(age * 1e9)),
        PAYLOAD_TYPE_WAKE_UP_EVENT=1,
        PAYLOAD_TYPE_VAD_EVENT=19,
        payload_type=1 if phase is None else 19,
        payload_wake_up_event=SimpleNamespace(
            doa_angle=angle, source=source, provider=3, confidence=0.95, keyword="唤醒词",
        ),
        payload_vad_event=SimpleNamespace(doa_angle=angle, provider=3, phase=phase),
        session_id=session,
        generation=1,
    )


class NativeDirectionTests(unittest.TestCase):
    def setUp(self):
        profiles = patch("speaker_direction._read_profile", return_value=None)
        profiles.start()
        self.addCleanup(profiles.stop)

    def test_requires_measured_angle_frame(self):
        direction = SpeakerDirection()
        direction.observe_event(event(275))
        self.assertIsNone(direction.estimate())

    def test_wraparound_matches_positive_left_in_base_frame(self):
        direction = SpeakerDirection(calibration=Calibration(350, 1, "base_link"))
        direction.observe_event(event(12))
        estimate = direction.estimate()
        self.assertEqual(estimate.source, "native_wake")
        self.assertAlmostEqual(estimate.yaw_rad, math.radians(22))
        self.assertGreater(estimate.confidence, 0.8)

    def test_wraparound_when_native_angle_increases_to_the_right(self):
        direction = SpeakerDirection(calibration=Calibration(10, -1, "base_link"))
        direction.observe_event(event(350))
        self.assertAlmostEqual(direction.estimate().yaw_rad, math.radians(20))

    def test_button_missing_stale_and_future_angles_are_ignored(self):
        direction = SpeakerDirection(calibration=Calibration(20, 1, "base_link"))
        for message in (event(-1), event(10, source=1), event(15, age=4), event(16, age=-1)):
            direction.observe_event(message)
        self.assertIsNone(direction.estimate())

    def test_vad_needs_two_consistent_phases_in_one_session(self):
        direction = SpeakerDirection(calibration=Calibration(20, 1, "base_link"))
        direction.observe_event(event(15, phase=1, age=0.3))
        self.assertIsNone(direction.estimate())
        direction.observe_event(event(18, phase=2))
        self.assertEqual(direction.estimate().source, "native_vad")
        direction.observe_event(event(60, age=0.05))
        self.assertIsNone(direction.estimate())

    def test_head_pose_at_capture_converts_to_base_frame(self):
        direction = SpeakerDirection(calibration=Calibration(270, 1, "head_link"))
        direction.observe_event(event(275))
        self.assertIsNone(direction.estimate())
        pose = (0., 0., math.sin(0.12), math.cos(0.12))
        direction._poses.append((time.monotonic() - 1., pose))
        self.assertIsNone(direction.estimate())
        direction._poses.append((time.monotonic() - 0.08, pose))
        self.assertAlmostEqual(direction.estimate().yaw_rad, math.radians(5) + 0.24)


@unittest.skipIf(np is None, "NumPy and OpenCV are required for calibrated direction tests")
class CalibratedDirectionTests(unittest.TestCase):
    @staticmethod
    def audio(offsets, seed):
        rng = np.random.default_rng(seed)
        source = rng.normal(0, 1500, 580)
        tracks = [source[24 + offset:24 + offset + 512] for offset in offsets]
        tracks.extend([rng.normal(0, 8, 512), rng.normal(0, 8, 512)])
        return np.column_stack(tracks).astype("<i2").tobytes()

    def test_pcm_template_fit_uses_measured_positions_and_accepts_stable_wake(self):
        positions = ((0, 4, -1, 3), (0, 1, 3, 4), (0, -4, -1, -5))
        signatures = [
            [_lag_signature(self.audio(offsets, i), np) for i in range(16)]
            for offsets in positions
        ]
        self.assertTrue(all(vector is not None for group in signatures for vector in group))
        calibration = PcmCalibration.fit((-0.61, 0., 0.61), signatures, np)
        self.assertAlmostEqual(calibration.match(signatures[2][0], np.array(calibration.signatures), np), 0.61)
        self.assertIsNone(calibration.match(np.array([12., 1., 0., 11., 2., 3.]), np.array(calibration.signatures), np))
        with patch("speaker_direction._read_profile", return_value=None):
            direction = SpeakerDirection()
        direction._pcm = calibration
        when = time.monotonic() - 0.1
        direction._poses.append((when, (0., 0., 0., 1.)))
        for i in range(10):
            direction._audio.append((when, self.audio(positions[0], i)))
        estimate = direction.estimate()
        self.assertEqual(estimate.source, "calibrated_pcm")
        self.assertAlmostEqual(estimate.yaw_rad, -0.61)

    def test_calibration_rejects_equivalent_positions_and_silence(self):
        samples = [_lag_signature(self.audio((0, 1, 3, 4), i), np) for i in range(16)]
        self.assertIsNone(_lag_signature(b"\0" * 6144, np))
        with self.assertRaises(ValueError):
            PcmCalibration.fit((-0.61, 0., 0.61), [samples] * 3, np)

    def test_visual_fallback_uses_camera_axes_and_current_head_rotation(self):
        follow = VisionFollow.__new__(VisionFollow)
        follow._np = np
        yaw = 0.2
        head = np.array([[math.cos(yaw), -math.sin(yaw), 0.],
                         [math.sin(yaw), math.cos(yaw), 0.], [0., 0., 1.]])
        follow._head_pose = (Stamp(1, time.monotonic()), (head, np.zeros(3)))
        optical = np.array([[0., 0., 1.], [-1., 0., 0.], [0., -1., 0.]])
        follow._mounts = {CAMERA: (optical, np.zeros(3))}
        follow._camera_cal = (1920, 1080, np.array([[1., 0., 0.5], [0., 1., 0.5], [0., 0., 1.]]), np.zeros(5))
        left = Detection(0, 0.9, (0.2, 0.15, 0.4, 0.7), (1.,))
        right = Detection(0, 0.9, (0.6, 0.15, 0.8, 0.7), (1.,))
        detector = SimpleNamespace(cv=cv2, detect=Mock(return_value=[left]))
        follow._load = lambda: detector
        self.assertAlmostEqual(follow.bearing(b"new JPEG"), math.atan(0.2) + yaw)
        detector.detect.return_value = [right]
        self.assertAlmostEqual(follow.bearing(b"new JPEG"), -math.atan(0.2) + yaw)
        detector.detect.return_value = [left, right]
        self.assertIsNone(follow.bearing(b"new JPEG"))
        follow._head_pose = (Stamp(1, time.monotonic() - 1.), (head, np.zeros(3)))
        detector.detect.return_value = [left]
        self.assertIsNone(follow.bearing(b"old JPEG"))


if __name__ == "__main__":
    unittest.main()
