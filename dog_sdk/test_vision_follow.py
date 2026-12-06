import math
import struct
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from vision_follow import (
    CAMERA,
    LIDAR,
    MAX_FORWARD,
    MAX_TURN,
    Detection,
    FaceTarget,
    Observation,
    Session,
    Stamp,
    VisionFollow,
    _FaceGaze,
    _choose_face,
    _clearance,
    _person,
    _same_person,
    _speed,
    _xyz,
)

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = np = None


def person(box=(0.34, 0.12, 0.66, 0.76), color=(1., 0.), score=0.92):
    return Detection(0, score, box, color)


def bare_follow():
    """Construct the worker state without a ROS connection or actuator."""
    follow = VisionFollow.__new__(VisionFollow)
    follow._session = None
    follow._closed = False
    follow._guard = threading.Lock()
    follow._allow = lambda: True
    follow._before_motion = lambda: None
    follow._publish = Mock()
    return follow


class FollowTrackingTests(unittest.TestCase):
    def test_requires_exclusive_centered_initial_person(self):
        self.assertIs(_person([person()], centered=True).label, 0)
        off_center = person(box=(0.02, 0.12, 0.25, 0.76))
        self.assertIsNone(_person([off_center], centered=True))
        self.assertIsNone(_person([person(), off_center], centered=True))
        self.assertIsNone(_person([person(score=0.49)], centered=True))

    def test_continuity_uses_original_appearance_and_recent_box(self):
        anchor = person()
        next_frame = person(box=(0.32, 0.12, 0.65, 0.77))
        self.assertTrue(_same_person(anchor, anchor, next_frame))
        self.assertFalse(_same_person(anchor, next_frame, person(color=(0., 1.))))
        self.assertFalse(_same_person(anchor, next_frame, person(box=(0.60, 0.12, 0.95, 0.76))))
        drifted = person(color=(0.70, math.sqrt(1 - 0.70 ** 2)))
        self.assertFalse(_same_person(anchor, drifted, drifted))

    def test_duplicate_camera_timestamp_prevents_start(self):
        follow = bare_follow()
        frame = Observation(Stamp(1, time.monotonic()), [person()], (480, 270))
        follow._observe = Mock(side_effect=[frame, frame])
        self.assertIn("确定跟随对象", follow.start(threading.Event()))
        self.assertFalse(follow.active)
        follow._publish.assert_not_called()

    def test_loss_or_extra_person_stops_without_reacquiring(self):
        for novel in ([], [person(), person(box=(0.0, 0.1, 0.25, 0.75))],
                      [person(color=(0., 1.))]):
            with self.subTest(detections=novel):
                follow = bare_follow()
                now = time.monotonic()
                initial = person()
                frame = Observation(Stamp(1, now), [initial], (480, 270))
                session = Session(threading.Event(), started=True, target=(frame, initial))
                follow._session = session
                follow._observe = Mock(return_value=Observation(Stamp(2, now), novel, (480, 270)))
                follow._track(session, initial)
                follow._observe.assert_called_once_with(session)
                self.assertFalse(follow.active)
                follow._publish.assert_called_once_with(0., 0.)

    def test_canceled_session_cannot_publish_waiting_nonzero(self):
        follow = bare_follow()
        now = time.monotonic()
        stamp = Stamp(1, now)
        frame = Observation(stamp, [person()], (480, 270))
        session = Session(threading.Event(), started=True, target=(frame, person()))
        follow._session = session
        follow._cloud, follow._head_pose = (stamp, object()), (stamp, object())
        follow._camera_cal = object()
        follow._mounts = {CAMERA: object(), LIDAR: object()}
        proof = (follow._cloud, follow._head_pose, follow._camera_cal,
                 follow._mounts[CAMERA], follow._mounts[LIDAR])
        follow._motion = Mock(return_value=((MAX_FORWARD, 0.), None, proof))
        accepted = []

        def receive(vx, wz, permit=None):
            if vx or wz:
                follow.stop()
                if permit():
                    accepted.append((vx, wz))
            else:
                accepted.append((vx, wz))

        follow._publish = receive
        follow._drive(session)
        self.assertEqual(accepted, [(0., 0.)])
        self.assertFalse(follow.active)

    def test_arena_interlock_stops_existing_session(self):
        follow = bare_follow()
        follow._allow = lambda: False
        session = Session(threading.Event(), started=True)
        follow._session = session
        follow._drive(session)
        follow._publish.assert_called_once_with(0., 0.)
        self.assertFalse(follow.active)

    def test_limited_speed_has_no_reverse_and_pauses_forward_to_align(self):
        self.assertEqual(_speed(1.3, 0.), (0., 0.))
        self.assertEqual(_speed(3.6, 0.), (MAX_FORWARD, 0.))
        self.assertEqual(_speed(2., 1.), (0., MAX_TURN))
        self.assertEqual(_speed(2., -1.), (0., -MAX_TURN))


class FaceGazeSelectionTests(unittest.TestCase):
    def test_requires_single_face_in_snapshot_or_unique_trusted_hint(self):
        left = FaceTarget(0.36, 0.1, 5., 0.15)
        right = FaceTarget(-0.36, 0.1, 5., 0.15)
        center = FaceTarget(0.17, 0.1, 5., 0.15)
        self.assertEqual(_choose_face([left], None, None), 0)
        self.assertIsNone(_choose_face([left, right], None, None))
        self.assertEqual(_choose_face([left, right], None, 0.35), 0)
        self.assertIsNone(_choose_face([left, center], None, 0.35))
        self.assertIsNone(_choose_face([right], None, 0.35))

    def test_tracking_requires_continuity_and_does_not_replace_a_lost_face(self):
        previous = FaceTarget(0.11, -0.1, 5., 0.15)
        same = FaceTarget(0.25, 0., 5.4, 0.16)
        competing = FaceTarget(-0.03, -0.1, 5.4, 0.18)
        moved_far = FaceTarget(-0.35, 0., 5.4, 0.16)
        self.assertEqual(_choose_face([same, moved_far], previous, -0.35), 0)
        self.assertIsNone(_choose_face([same, competing], previous, None))
        self.assertIsNone(_choose_face([moved_far], previous, -0.35))
        self.assertIsNone(_choose_face([FaceTarget(0.11, -0.1, 5., 0.15)], previous, None))
        self.assertIsNone(_choose_face([FaceTarget(0.11, -0.1, 7., 0.15)], previous, None))
        self.assertIsNone(_choose_face([FaceTarget(0.11, -0.1, 5.4, 0.29)], previous, None))


@unittest.skipIf(np is None, "Run with NumPy and OpenCV for point-cloud tests")
class FollowGeometryTests(unittest.TestCase):
    @staticmethod
    def corridor():
        azimuth = np.radians(np.repeat([-20., -10., 0., 10., 20.], 5))
        x = np.full(azimuth.shape, 2.)
        return np.column_stack([x, x * np.tan(azimuth), np.zeros_like(x)])

    @staticmethod
    def cloud(points, *, big_endian=False):
        fields = [SimpleNamespace(name=axis, offset=4 * i, datatype=7, count=1)
                  for i, axis in enumerate("xyz")]
        data = b"".join(
            struct.pack(">fff" if big_endian else "<fff", *p) + b"\0" * 14
            for p in points
        )
        return SimpleNamespace(
            fields=fields, width=len(points), height=1, point_step=26, row_step=len(data),
            data=data, is_bigendian=big_endian,
        )

    def test_cloud_uses_byte_order_and_vendor_record_stride(self):
        points = np.tile([-1.9, 0.2, 0.01], (100, 1))
        for big_endian in (True, False):
            message = self.cloud(points, big_endian=big_endian)
            np.testing.assert_allclose(_xyz(message, np), points, rtol=1e-6)
            message.data = message.data[:-1]
            self.assertIsNone(_xyz(message, np))

    def test_clearance_requires_returns_across_corridor_and_stops_for_near_hit(self):
        points = self.corridor()
        self.assertIsNone(_clearance(points, np))
        self.assertIn("覆盖不够", _clearance(points[5:], np))
        blocked = np.vstack([points, [0.7, 0.25, 0.08]])
        self.assertIn("太近", _clearance(blocked, np))

    def test_verified_transforms_drive_only_when_range_and_camera_are_fresh(self):
        follow = bare_follow()
        follow._np = np
        follow._detector = SimpleNamespace(cv=cv2)
        follow._camera_cal = (1920, 1080, np.array([
            [0.42, 0., 0.5], [0., 0.74, 0.5], [0., 0., 1.],
        ]), np.zeros(8))
        camera_rotation = np.array([[0., 0., 1.], [-1., 0., 0.], [0., -1., 0.]])
        lidar_rotation = np.diag([-1., -1., 1.])
        follow._mounts = {CAMERA: (camera_rotation, np.zeros(3)), LIDAR: (lidar_rotation, np.zeros(3))}
        now = time.monotonic()
        head = (Stamp(1, now - 0.04), (np.eye(3), np.zeros(3)))
        follow._head_pose = head
        centered = np.column_stack([
            np.full(100, 2.), np.linspace(-0.1, 0.1, 100), np.linspace(-0.06, 0.30, 100),
        ])
        cloud = self.cloud(np.vstack([self.corridor(), centered]) @ lidar_rotation)
        follow._cloud = Stamp(2, now - 0.2), cloud
        observation = Observation(Stamp(3, now - 0.08), [person()], (480, 270))
        pair = observation, person()
        velocity, reason, proof = follow._motion(pair)
        self.assertIsNone(reason)
        self.assertIsNotNone(proof)
        self.assertEqual(velocity, (MAX_FORWARD, 0.))

        follow._cloud = Stamp(2, now - 1.), cloud
        self.assertEqual(follow._motion(pair)[0], (0., 0.))
        follow._cloud = Stamp(2, now - 0.20), cloud
        follow._head_pose = None
        self.assertEqual(follow._motion(pair)[0], (0., 0.))
        follow._head_pose = head
        expired = Observation(Stamp(3, now - 1.), [person()], (480, 270))
        self.assertEqual(follow._motion((expired, person()))[0], (0., 0.))

    def test_face_gaze_uses_eye_landmarks_and_rejects_identity_change(self):
        gaze = _FaceGaze.__new__(_FaceGaze)
        gaze.np, gaze.cv = np, cv2
        row = np.array([[90, 60, 70, 80, 103, 83, 143, 89, 124, 104, 107, 121, 141, 122, .95]], np.float32)
        gaze.detector = Mock()
        gaze.detector.detect.return_value = 1, row
        gaze.recognizer = Mock()
        gaze.recognizer.feature.side_effect = [np.array([[1., 0.]]), np.array([[0., 1.]])]
        frame = cv2.imencode(".jpg", np.zeros((270, 480, 3), dtype=np.uint8))[1].tobytes()
        intrinsics = np.array([[1., 0., 0.5], [0., 1., 0.5], [0., 0., 1.]])
        calibration = (1920, 1080, intrinsics, np.zeros(8))
        optical = (np.array([[0., 0., 1.], [-1., 0., 0.], [0., -1., 0.]]), np.zeros(3))
        base = np.eye(3), np.zeros(3)
        selected = gaze.target(frame, base, calibration, optical, 10., None, None)
        self.assertAlmostEqual(selected.yaw_rad, math.atan(0.5 - 123 / 480))
        self.assertLess(selected.pitch_rad, 0.)
        self.assertEqual(selected.anchor, (1., 0.))
        self.assertIsNone(gaze.target(frame, base, calibration, optical, 10.1, selected, None))

    def test_face_projection_uses_pose_near_the_jpeg_capture(self):
        follow = bare_follow()
        follow._camera_cal = object()
        follow._mounts = {CAMERA: object()}
        now = time.monotonic()
        older_pose = (Stamp(1, now - 0.14), object())
        follow._head_pose = (Stamp(2, now), object())
        follow._head_poses = older_pose, follow._head_pose
        follow._face_lock = threading.Lock()
        follow._face_gaze = Mock()
        image = b"\xff\xd8example"
        follow.face_target(image, captured_at=now - 0.13)
        self.assertIs(follow._face_gaze.target.call_args.args[1], older_pose[1])
        follow._face_gaze.target.reset_mock()
        follow.face_target(image, captured_at=now - 0.4)
        follow._face_gaze.target.assert_not_called()


if __name__ == "__main__":
    unittest.main()
