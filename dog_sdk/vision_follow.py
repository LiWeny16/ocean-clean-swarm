"""Local COCO perception and opt-in following for the Vbot presenter."""

from __future__ import annotations

import hashlib
import logging
import math
import os
import tempfile
import threading
import time
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

MODEL = Path(__file__).resolve().with_name("vision_models") / "yolox_nano.onnx"
MODEL_URL = "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_nano.onnx"
MODEL_SIZE = 3_659_407
MODEL_SHA256 = "c789161ed43c8269fcd4e67c67eeeb4e80c622da2eb296a20bc6007bd18a0b7d"
LABELS = (
    "人", "自行车", "汽车", "摩托车", "飞机", "公交车", "火车", "卡车", "船",
    "红绿灯", "消防栓", "停车标志", "停车计时器", "长椅", "鸟", "猫", "狗",
    "马", "羊", "牛", "大象", "熊", "斑马", "长颈鹿", "背包", "雨伞", "手提包",
    "领带", "行李箱", "飞盘", "雪橇板", "滑雪板", "球", "风筝", "球棒", "棒球手套",
    "滑板", "冲浪板", "网球拍", "瓶子", "高脚杯", "杯子", "叉子", "刀", "勺子",
    "碗", "香蕉", "苹果", "三明治", "橙子", "西兰花", "胡萝卜", "热狗",
    "披萨", "甜甜圈", "蛋糕", "椅子", "沙发", "盆栽", "床", "桌子", "马桶",
    "电视", "笔记本电脑", "鼠标", "遥控器", "键盘", "手机", "微波炉", "烤箱",
    "烤面包机", "水槽", "冰箱", "书", "时钟", "花瓶", "剪刀", "泰迪熊", "吹风机", "牙刷",
)
CAMERA = "stereo_left"
LIDAR = "lidar"
HEAD = "head_link"
BASE = "base_link"
VISION_AGE = 0.57
LIDAR_AGE = 0.54
HEAD_AGE = 0.24
PERIOD = 0.05
FOLLOW_DISTANCE = 1.45
STOP_DISTANCE = 0.90
MAX_FORWARD = 0.12
MAX_TURN = 0.15
FACE_MAX_GAP = 1.25


def install_model() -> Path:
    """Install the release asset atomically, after verifying its pinned digest."""
    if MODEL.is_file() and hashlib.sha256(MODEL.read_bytes()).hexdigest() == MODEL_SHA256:
        return MODEL
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with http.open(MODEL_URL, timeout=25) as response:
        data = response.read(MODEL_SIZE + 1)
    if len(data) != MODEL_SIZE or hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        raise ValueError("YOLOX-Nano release asset failed verification")
    MODEL.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=MODEL.parent, delete=False) as scratch:
        scratch.write(data)
        source = Path(scratch.name)
    try:
        os.replace(source, MODEL)
    finally:
        source.unlink(missing_ok=True)
    return MODEL


@dataclass(frozen=True)
class Detection:
    label: int
    confidence: float
    box: tuple[float, float, float, float]
    appearance: tuple[float, ...] = ()

    @property
    def center(self) -> float:
        return (self.box[0] + self.box[2]) / 2

    @property
    def height(self) -> float:
        return self.box[3] - self.box[1]


class YoloNano:
    """The official 416px Megvii export produces undecoded 85-column rows."""

    def __init__(self, path: Path = MODEL):
        import cv2
        import numpy as np

        self.cv = cv2
        self.np = np
        self.net = cv2.dnn.readNetFromONNX(str(path))
        self.lock = threading.Lock()
        grids, strides = [], []
        for stride in (8, 16, 32):
            y, x = np.indices((416 // stride, 416 // stride))
            grids.append(np.column_stack((x.ravel(), y.ravel())))
            strides.append(np.full(x.size, stride))
        self.grid = np.vstack(grids)
        self.stride = np.concatenate(strides)[:, None]

    def detect(self, jpeg: bytes) -> list[Detection] | None:
        cv, np = self.cv, self.np
        if not jpeg.startswith(b"\xff\xd8") or len(jpeg) > 400_000:
            return None
        frame = cv.imdecode(np.frombuffer(jpeg, np.uint8), cv.IMREAD_COLOR)
        if frame is None:
            return None
        height, width = frame.shape[:2]
        scale = 416 / max(width, height)
        image = np.full((416, 416, 3), 114, dtype=np.uint8)
        resized = cv.resize(frame, (round(width * scale), round(height * scale)))
        image[: resized.shape[0], : resized.shape[1]] = resized
        with self.lock:
            self.net.setInput(cv.dnn.blobFromImage(image))
            out = self.net.forward()[0]
        if out.shape != (len(self.grid), 85):
            raise ValueError(f"Unexpected YOLOX-Nano output shape {out.shape}")
        classes = np.argmax(out[:, 5:], axis=1)
        conf = out[:, 4] * out[np.arange(len(out)), classes + 5]
        selected = np.flatnonzero(np.isfinite(out[:, :5]).all(axis=1) & (conf >= 0.28))
        centers = (out[selected, :2] + self.grid[selected]) * self.stride[selected] / scale
        sizes = np.exp(np.clip(out[selected, 2:4], -8, 8)) * self.stride[selected] / scale
        starts = np.clip(centers - sizes / 2, 0, [width, height])
        ends = np.clip(centers + sizes / 2, 0, [width, height])
        boxes = np.column_stack((starts, ends - starts))
        results = []
        for label in np.unique(classes[selected]):
            group = np.flatnonzero((classes[selected] == label) & (boxes[:, 2:].min(axis=1) >= 6))
            if not len(group):
                continue
            keep = cv.dnn.NMSBoxes(boxes[group].tolist(), conf[selected[group]].tolist(), 0.27, 0.48)
            for item in np.asarray(keep).reshape(-1):
                idx = group[item]
                x, y, w, h = boxes[idx]
                appearance = self._appearance(frame, x, y, w, h) if label == 0 else ()
                results.append(Detection(
                    int(label), float(conf[selected[idx]]),
                    (x / width, y / height, (x + w) / width, (y + h) / height), appearance,
                ))
        return sorted(results, key=lambda obj: obj.confidence, reverse=True)

    def _appearance(self, image, x, y, w, h) -> tuple[float, ...]:
        cv, np = self.cv, self.np
        crop = image[round(y + h * 0.21):round(y + h * 0.69),
                     round(x + w * 0.22):round(x + w * 0.78)]
        if crop.size < 150:
            return ()
        hsv = cv.cvtColor(crop, cv.COLOR_BGR2HSV)
        parts = []
        for region in np.array_split(hsv, 2):
            hist = cv.calcHist([region], [0, 1, 2], None, [12, 4, 4], [0, 180, 0, 256, 0, 256]).ravel()
            parts.extend(np.sqrt(hist / (2 * hist.sum())).tolist())
        return tuple(parts)


def _person(objects: list[Detection], *, centered: bool) -> Detection | None:
    people = [obj for obj in objects if obj.label == 0]
    if len(people) != 1:
        return None
    person = people[0]
    margin = 0.29 if centered else 0.12
    if (person.confidence < (0.50 if centered else 0.43)
            or not margin <= person.center <= 1 - margin
            or person.height < 0.22 or not person.appearance):
        return None
    return person


def _same_person(anchor: Detection, previous: Detection, current: Detection) -> bool:
    ax1, ay1, ax2, ay2 = previous.box
    bx1, by1, bx2, by2 = current.box
    overlap = max(0., min(ax2, bx2) - max(ax1, bx1)) * max(0., min(ay2, by2) - max(ay1, by1))
    union = (ax2 - ax1) * (ay2 - ay1) + (bx2 - bx1) * (by2 - by1) - overlap
    return (
        overlap >= 0.34 * union
        and abs(previous.center - current.center) <= 0.11
        and 0.68 <= current.height / previous.height <= 1.45
        and all(
            sum(a * b for a, b in zip(sample.appearance, current.appearance)) >= cutoff
            for sample, cutoff in ((anchor, 0.81), (previous, 0.86))
        )
    )


@dataclass(frozen=True)
class Stamp:
    ns: int
    captured: float

    def fresh(self, now: float, max_age: float) -> bool:
        return 0 <= now - self.captured <= max_age

    @classmethod
    def from_ros(cls, stamp, max_age: float) -> Stamp | None:
        source = stamp.sec * 1_000_000_000 + stamp.nanosec
        age = (time.time_ns() - source) / 1e9
        if source <= 0 or not -0.02 <= age <= max_age:
            return None
        return cls(source, time.monotonic() - max(0., age))


def _rigid(transform, np):
    p, q = transform.translation, transform.rotation
    x, y, z, w = q.x, q.y, q.z, q.w
    norm = math.sqrt(x * x + y * y + z * z + w * w)
    if not 0.99 <= norm <= 1.01 or not all(math.isfinite(v) and abs(v) < 1 for v in (p.x, p.y, p.z)):
        return None
    x, y, z, w = (v / norm for v in (x, y, z, w))
    rotation = np.array([
        [1 - 2 * (y*y + z*z), 2 * (x*y - w*z), 2 * (x*z + w*y)],
        [2 * (x*y + w*z), 1 - 2 * (x*x + z*z), 2 * (y*z - w*x)],
        [2 * (x*z - w*y), 2 * (y*z + w*x), 1 - 2 * (x*x + y*y)],
    ])
    return rotation, np.array([p.x, p.y, p.z])


def _xyz(message, np):
    offset = {f.name: f.offset for f in message.fields
              if f.datatype == 7 and f.count == 1 and 0 <= f.offset <= message.point_step - 4}
    if (not all(axis in offset for axis in "xyz")
            or not 100 <= message.width * message.height <= 100_000
            or message.row_step < message.point_step * message.width
            or len(message.data) < message.row_step * message.height):
        return None
    endian = ">f4" if message.is_bigendian else "<f4"
    dtype = {"names": list("xyz"), "formats": [endian] * 3,
             "offsets": [offset[axis] for axis in "xyz"], "itemsize": message.point_step}
    view = np.ndarray(
        (message.height, message.width), dtype=dtype, buffer=message.data,
        strides=(message.row_step, message.point_step),
    )
    points = np.column_stack([view[axis].ravel() for axis in "xyz"])
    return points[np.isfinite(points).all(axis=1)]


def _clearance(points, np) -> str | None:
    """Require observable low returns across the swept corridor of the body."""
    x, y, z = points.T
    obstacle = ((x > 0.27) & (x < STOP_DISTANCE) & (np.abs(y) < 0.44)
                & (z > -0.36) & (z < 0.85))
    if obstacle.any():
        return "我看到前方距离太近，先停在这里。"
    low = (x >= STOP_DISTANCE) & (x <= 7.0) & (z > -0.30) & (z < 0.27)
    bearings = np.degrees(np.arctan2(y[low], x[low]))
    bins, _ = np.histogram(bearings, bins=(-25, -15, -5, 5, 15, 25))
    if (bins < 3).any():
        return "前方的测距覆盖不够，我先留在原地。"
    return None


def _speed(x: float, y: float) -> tuple[float, float]:
    heading = math.atan2(y, x)
    turn = math.copysign(min(MAX_TURN, 0.7 * abs(heading)), heading) if abs(heading) > 0.07 else 0.
    forward = min(MAX_FORWARD, max(0., 0.25 * (x - FOLLOW_DISTANCE))) if abs(heading) < 0.19 else 0.
    return forward, turn


@dataclass(frozen=True)
class Observation:
    stamp: Stamp
    detections: list[Detection]
    dimensions: tuple[int, int]


@dataclass(frozen=True)
class FaceTarget:
    """A face ray in base_link, with positive left yaw and downward pitch."""

    yaw_rad: float
    pitch_rad: float
    captured: float
    scale: float
    anchor: tuple[float, ...] = field(default=(), repr=False)


def _choose_face(candidates: list[FaceTarget], previous: FaceTarget | None,
                 hint_yaw: float | None) -> int | None:
    if previous is not None:
        eligible = [
            index for index, face in enumerate(candidates)
            if 0 < face.captured - previous.captured <= FACE_MAX_GAP
            and abs(face.yaw_rad - previous.yaw_rad) <= 0.28
            and abs(face.pitch_rad - previous.pitch_rad) <= 0.23
            and 0.56 <= face.scale / previous.scale <= 1.78
        ]
        return eligible[0] if len(eligible) == 1 else None
    if hint_yaw is None or not math.isfinite(hint_yaw):
        return 0 if len(candidates) == 1 else None
    eligible = [index for index, face in enumerate(candidates)
                if abs(face.yaw_rad - hint_yaw) <= 0.30]
    return eligible[0] if len(eligible) == 1 else None


class _FaceGaze:
    def __init__(self):
        import cv2
        import numpy as np
        from face_roster import DETECTOR, MODELS, RECOGNIZER

        self.cv = cv2
        self.np = np
        self.detector = cv2.FaceDetectorYN_create(str(MODELS / DETECTOR), "", (480, 270), 0.82, 0.3, 30)
        model = MODELS / RECOGNIZER
        self.recognizer = cv2.FaceRecognizerSF_create(str(model), "") if model.is_file() else None

    def target(self, jpeg, head, calibration, mount, captured, previous, hint_yaw):
        np, cv = self.np, self.cv
        frame = cv.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv.IMREAD_COLOR)
        if frame is None:
            return None
        height, width = frame.shape[:2]
        if width * calibration[1] != height * calibration[0]:
            return None
        self.detector.setInputSize((width, height))
        _, raw = self.detector.detect(frame)
        if raw is None:
            return None
        candidates, rows = [], []
        for row in raw:
            x, y, w, h = row[:4]
            if min(w, h) < 22 or not np.isfinite(row).all() or x < -2 or y < -2:
                continue
            if x + w > width + 2 or y + h > height + 2:
                continue
            # Aim halfway between the eye landmarks.
            center_u = float(row[4] + row[6]) / (2 * width)
            center_v = float(row[5] + row[7]) / (2 * height)
            ray = _camera_ray(center_u, center_v, calibration, mount, head, cv, np)
            if ray is None:
                continue
            yaw = math.atan2(ray[1], ray[0])
            pitch = math.atan2(-ray[2], math.hypot(ray[0], ray[1]))
            candidates.append(FaceTarget(yaw, pitch, captured, math.sqrt((w / width) * (h / height))))
            rows.append(row)
        selected = _choose_face(candidates, previous, hint_yaw)
        if selected is None:
            return None
        face = candidates[selected]
        anchor = previous.anchor if previous is not None else ()
        if self.recognizer is not None:
            crop = self.recognizer.alignCrop(frame, rows[selected])
            vector = self.recognizer.feature(crop).ravel()
            norm = float(np.linalg.norm(vector))
            if norm <= 0 or not np.isfinite(vector).all():
                return None
            feature = tuple(float(value) for value in vector / norm)
            if anchor and sum(a * b for a, b in zip(anchor, feature)) < 0.46:
                return None
            anchor = anchor or feature
        return FaceTarget(face.yaw_rad, face.pitch_rad, face.captured, face.scale, anchor)


@dataclass
class Session:
    cancel: threading.Event
    ended: threading.Event = field(default_factory=threading.Event)
    target: tuple[Observation, Detection] | None = None
    started: bool = False


class VisionFollow:
    def __init__(self, node, *, before_motion, publish_velocity, allow_motion, model_path=None):
        from camera_msgs.msg import JpegRequest
        from camera_msgs.srv import GetJpegImages
        from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy
        from sensor_msgs.msg import CameraInfo, PointCloud2
        from tf2_msgs.msg import TFMessage
        import numpy as np

        self._np = np
        self._path = Path(model_path) if model_path else MODEL
        self._detector = None
        self._detector_lock = threading.Lock()
        self._face_gaze: _FaceGaze | None = None
        self._face_lock = threading.Lock()
        self._guard = threading.Lock()
        self._closed = False
        self._session: Session | None = None
        self._camera_cal: tuple | None = None
        self._mounts = {}
        self._head_pose: tuple | None = None
        self._head_poses: tuple = ()
        self._cloud: tuple | None = None
        self._before_motion = before_motion
        self._publish = publish_velocity
        self._allow = allow_motion
        self._request = GetJpegImages.Request
        self._jpeg = JpegRequest
        self._client = node.create_client(GetJpegImages, "/get_jpeg_images")
        realtime = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
        latched = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE,
                             durability=DurabilityPolicy.TRANSIENT_LOCAL)
        node.create_subscription(PointCloud2, "/lidar_points", self._receive_cloud, realtime)
        node.create_subscription(TFMessage, "/tf", self._receive_head, realtime)
        node.create_subscription(TFMessage, "/tf_static", self._receive_mounts, latched)
        node.create_subscription(CameraInfo, "/stereo_left/camera_info", self._receive_camera, latched)

    def _load(self) -> YoloNano:
        with self._detector_lock:
            if self._detector is None:
                self._detector = YoloNano(self._path)
            return self._detector

    def describe(self, jpeg: bytes) -> str:
        try:
            objects = self._load().detect(jpeg)
        except Exception as exc:
            logger.warning("Local vision unavailable (%s)", type(exc).__name__)
            return "本地视觉暂时不可用。"
        if objects is None:
            return "这帧画面没有看清。"
        counts = Counter(obj.label for obj in objects if obj.confidence >= 0.46)
        if not counts:
            return "画面里暂时没有清楚可辨的人或物体。"
        parts = [f"{count}位队长" if label == 0 else LABELS[label]
                 for label, count in list(counts.items())[:5]]
        return "我看到" + "、".join(parts) + "。"

    def bearing(self, jpeg: bytes) -> float | None:
        """Estimate a single visible person's yaw in base_link from a new JPEG."""
        now = time.monotonic()
        head, cal, mount = self._head_pose, self._camera_cal, self._mounts.get(CAMERA)
        if head is None or cal is None or mount is None or not head[0].fresh(now, HEAD_AGE):
            return None
        try:
            detector = self._load()
            objects = detector.detect(jpeg)
            person = _person(objects, centered=False) if objects else None
            if person is None or person.confidence < 0.52 or time.monotonic() - now > VISION_AGE:
                return None
            return _person_bearing(person, cal, mount, head[1], detector.cv, self._np)
        except Exception as exc:
            logger.warning("Visible person direction unavailable (%s)", type(exc).__name__)
            return None

    def face_target(self, jpeg: bytes, previous: FaceTarget | None = None, hint_yaw: float | None = None,
                    *, captured_at: float | None = None) -> FaceTarget | None:
        """Measure the single face that is consistent with the current gaze session."""
        now = time.monotonic()
        head, cal, mount = self._head_pose, self._camera_cal, self._mounts.get(CAMERA)
        if head is None or cal is None or mount is None or not head[0].fresh(now, HEAD_AGE):
            return None
        captured = now if captured_at is None else captured_at
        if not 0 <= now - captured <= VISION_AGE or len(jpeg) > 400_000 or not jpeg.startswith(b"\xff\xd8"):
            return None
        if captured_at is not None:
            head = min(self._head_poses or (head,), key=lambda sample: abs(sample[0].captured - captured))
            if abs(head[0].captured - captured) > 0.16:
                return None
        try:
            with self._face_lock:
                if self._face_gaze is None:
                    self._face_gaze = _FaceGaze()
                target = self._face_gaze.target(jpeg, head[1], cal, mount, captured, previous, hint_yaw)
            return target if time.monotonic() - captured <= VISION_AGE else None
        except Exception as exc:
            logger.debug("Visual face tracking unavailable (%s)", type(exc).__name__)
            return None

    @property
    def active(self) -> bool:
        session = self._session
        return bool(session and session.started and not session.cancel.is_set() and not session.ended.is_set())

    def _live(self, session: Session) -> bool:
        return self._session is session and not session.cancel.is_set() and not session.ended.is_set()

    def _finish(self, session: Session) -> None:
        with self._guard:
            if self._session is not session:
                return
            self._session = None
            session.ended.set()
        if session.started:
            try:
                self._publish(0., 0.)
            except Exception as exc:
                logger.warning("Could not send follow stop (%s)", type(exc).__name__)

    def stop(self) -> None:
        if (session := self._session) is not None:
            self._finish(session)

    def close(self) -> None:
        with self._guard:
            self._closed = True
        self.stop()

    def start(self, cancel: threading.Event, doa_deg=None) -> str:
        """Acquire only a single centered person. Firmware DOA axes are uncalibrated."""
        self.stop()
        session = Session(cancel)
        with self._guard:
            if self._closed or cancel.is_set():
                return ""
            if self._session is not None:
                return "我正在确认跟随对象。"
            self._session = session
        try:
            first = self._observe(session)
            if first is None:
                return "我还没看清前方。请站到我的正前方，再说跟着我。"
            anchor = _person(first.detections, centered=True)
            if anchor is None:
                return "请由要带路的队长一个人站到正前方，再说跟着我。"
            second = self._observe(session)
            target = _person(second.detections, centered=True) if second else None
            if (second is None or second.stamp.ns <= first.stamp.ns
                    or target is None or not _same_person(anchor, anchor, target)):
                return "我还不能确定跟随对象。请站稳，再说跟着我。"
            if not self._live(session):
                return ""
            if notice := self._before_motion():
                return notice
            if not self._live(session) or not self._allow():
                return "当前状态需要保持原地。"
            session.target = second, target
            _, notice, _ = self._motion(session.target)
            if notice:
                return "我看到正前方有一位队长。" + notice
            with self._guard:
                if not self._live(session):
                    return ""
                session.started = True
            threading.Thread(target=self._track, args=(session, anchor), daemon=True, name="vbot-follow-vision").start()
            threading.Thread(target=self._drive, args=(session,), daemon=True, name="vbot-follow-safety").start()
            return "我锁定你了。请慢慢带路。想停时就说停下。"
        except Exception as exc:
            logger.warning("Could not start visual follow (%s)", type(exc).__name__)
            self._finish(session)
            return "本地视觉暂时不可用，我留在原地。"
        finally:
            if not session.started:
                self._finish(session)

    def _observe(self, session: Session) -> Observation | None:
        if not self._live(session) or not self._client.service_is_ready():
            return None
        detector = self._load()
        if not self._live(session):
            return None
        request = self._request()
        request.request = [self._jpeg(channel_id=0, width=640, height=360, quality=75, undistort=False)]
        future = self._client.call_async(request)
        deadline = time.monotonic() + 0.38
        try:
            while self._live(session) and time.monotonic() < deadline and not future.done():
                session.ended.wait(0.015)
            if not self._live(session) or not future.done() or future.cancelled():
                return None
            frames = future.result().response
            if len(frames) != 1 or frames[0].status != 0 or frames[0].header.frame_id != CAMERA:
                return None
            frame = frames[0]
            stamp = Stamp.from_ros(frame.header.stamp, VISION_AGE)
            if stamp is None or not 0 < len(frame.data) <= 400_000:
                return None
            objects = detector.detect(bytes(frame.data))
            if objects is None or not stamp.fresh(time.monotonic(), VISION_AGE):
                return None
            if not 0 < frame.width <= 1920 or not 0 < frame.height <= 1080:
                return None
            return Observation(stamp, objects, (frame.width, frame.height))
        finally:
            if not future.done():
                future.cancel()

    def _track(self, session: Session, anchor: Detection) -> None:
        try:
            assert session.target is not None
            previous, current = session.target
            while self._live(session):
                observation = self._observe(session)
                if observation is None or observation.stamp.ns <= previous.stamp.ns:
                    return
                person = _person(observation.detections, centered=False)
                if person is None or not _same_person(anchor, current, person):
                    return
                previous, current = observation, person
                session.target = previous, current
        except Exception as exc:
            logger.warning("Visual tracking interrupted (%s)", type(exc).__name__)
        finally:
            self._finish(session)

    def _drive(self, session: Session) -> None:
        try:
            while self._live(session) and self._allow():
                pair = session.target
                velocity, reason, inputs = self._motion(pair)
                if reason:
                    logger.info("Visual follow stopped: %s", reason)
                    return
                if pair is None or inputs is None:
                    return
                stamp = pair[0].stamp
                cloud, head, camera_cal, camera_mount, lidar_mount = inputs

                def permit() -> bool:
                    now = time.monotonic()
                    return (
                        self._live(session) and self._allow()
                        and session.target is pair and self._cloud is cloud and self._head_pose is head
                        and self._camera_cal is camera_cal and self._mounts.get(CAMERA) is camera_mount
                        and self._mounts.get(LIDAR) is lidar_mount
                        and stamp.fresh(now, VISION_AGE) and cloud[0].fresh(now, LIDAR_AGE)
                        and head[0].fresh(now, HEAD_AGE)
                    )

                if permit():
                    self._publish(*velocity, permit)
                session.ended.wait(PERIOD)
        except Exception as exc:
            logger.warning("Visual safety loop interrupted (%s)", type(exc).__name__)
        finally:
            self._finish(session)

    def _receive_head(self, message) -> None:
        for edge in message.transforms:
            if edge.header.frame_id == BASE and edge.child_frame_id == HEAD:
                stamp = Stamp.from_ros(edge.header.stamp, HEAD_AGE)
                transform = _rigid(edge.transform, self._np)
                self._head_pose = (stamp, transform) if stamp and transform is not None else None
                if self._head_pose is not None:
                    self._head_poses = (*self._head_poses[-15:], self._head_pose)

    def _receive_mounts(self, message) -> None:
        for edge in message.transforms:
            if edge.header.frame_id == HEAD and edge.child_frame_id in (CAMERA, LIDAR):
                self._mounts[edge.child_frame_id] = _rigid(edge.transform, self._np)

    def _receive_camera(self, message) -> None:
        np = self._np
        if message.header.frame_id != CAMERA:
            return
        matrix = np.array(message.k, dtype=np.float64).reshape((3, 3))
        distortion = np.array(message.d, dtype=np.float64)
        if (message.distortion_model not in ("plumb_bob", "rational_polynomial")
                or len(distortion) not in (4, 5, 8)
                or not np.isfinite(matrix).all() or not np.isfinite(distortion).all()
                or min(message.width, message.height, matrix[0, 0], matrix[1, 1]) <= 0):
            self._camera_cal = None
            return
        matrix[0] /= message.width
        matrix[1] /= message.height
        self._camera_cal = message.width, message.height, matrix, distortion

    def _receive_cloud(self, message) -> None:
        stamp = Stamp.from_ros(message.header.stamp, LIDAR_AGE)
        self._cloud = (stamp, message) if stamp and message.header.frame_id == LIDAR else None

    def _motion(self, target: tuple[Observation, Detection] | None):
        now = time.monotonic()
        np = self._np
        halted = (0., 0.)
        head, cloud, cal = self._head_pose, self._cloud, self._camera_cal
        camera_mount, lidar_mount = self._mounts.get(CAMERA), self._mounts.get(LIDAR)
        if target is None or not target[0].stamp.fresh(now, VISION_AGE):
            return halted, "相机画面更新超时，我先停在这里。", None
        observation, person = target
        width, height = observation.dimensions
        if (head is None or cloud is None or cal is None or camera_mount is None or lidar_mount is None
                or not head[0].fresh(now, HEAD_AGE) or not cloud[0].fresh(now, LIDAR_AGE)
                or abs(cloud[0].captured - observation.stamp.captured) > 0.40
                or width * cal[1] != height * cal[0]):
            return halted, "安全测距数据还没准备好，我先留在原地。", None
        head_rotation, head_translation = head[1]
        camera_rotation, camera_translation = camera_mount
        if min(head_rotation[0, 0], head_rotation[2, 2], camera_rotation[0, 2]) < 0.985:
            return halted, "请等我看向正前方，再试一次。", None
        raw = _xyz(cloud[1], np)
        if raw is None:
            return halted, "前方测距不完整，我先停在这里。", None
        lidar_rotation, lidar_translation = lidar_mount
        points_in_head = raw @ lidar_rotation.T + lidar_translation
        points_in_base = points_in_head @ head_rotation.T + head_translation
        if blocked := _clearance(points_in_base, np):
            return halted, blocked, None
        x1, y1, x2, y2 = person.box
        if person.height > 0.86 or y2 >= 0.995:
            return halted, "你离我很近，我先留在原地。", None
        # Project LiDAR points from the same head into the unrectified left JPEG.
        optical = (points_in_head - camera_translation) @ camera_rotation
        ahead = (optical[:, 2] > STOP_DISTANCE - 0.20) & (optical[:, 2] < 4.0)
        if ahead.sum() < 8:
            return halted, "我还无法确认你的距离，先留在原地。", None
        points = points_in_base[ahead]
        cv = self._detector.cv
        projected, _ = cv.projectPoints(optical[ahead], np.zeros(3), np.zeros(3), cal[2], cal[3])
        u, v = projected.reshape(-1, 2).T
        margin_x, margin_y = 0.18 * (x2 - x1), 0.12 * (y2 - y1)
        inside = (u > x1 + margin_x) & (u < x2 - margin_x) & (v > y1 + margin_y) & (v < y2 - margin_y)
        cluster = points[inside]
        if len(cluster) >= 8:
            nearest = np.quantile(cluster[:, 0], 0.2)
            cluster = cluster[np.abs(cluster[:, 0] - nearest) <= 0.22]
            if len(cluster) >= 8:
                x, y = np.median(cluster[:, :2], axis=0)
                if STOP_DISTANCE <= x <= 3.7:
                    return _speed(x, y), None, (cloud, head, cal, camera_mount, lidar_mount)
        return halted, "我还无法确认你的距离，先留在原地。", None


def _person_bearing(person: Detection, calibration, mount, head_pose, cv, np) -> float | None:
    ray = _camera_ray(person.center, person.box[1] + 0.25 * person.height, calibration, mount, head_pose, cv, np)
    return math.atan2(ray[1], ray[0]) if ray is not None else None


def _camera_ray(u, v, calibration, mount, head_pose, cv, np):
    center = np.array([[[u, v]]], dtype=np.float64)
    normalized = cv.undistortPoints(center, calibration[2], calibration[3]).ravel()
    ray = head_pose[0] @ mount[0] @ np.r_[normalized, 1.]
    return ray if np.isfinite(ray).all() and ray[0] > 0 else None


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("download",))
    parser.parse_args()
    print(install_model())
