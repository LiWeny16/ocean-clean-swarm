from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass
from typing import Protocol

import cv2
import numpy as np

from ocean_board.config import CameraConfig

logger = logging.getLogger(__name__)


@dataclass
class FramePacket:
    color_bgr: np.ndarray
    depth_mm: np.ndarray | None
    timestamp: float
    backend: str


class CameraBackend(Protocol):
    def start(self) -> None: ...
    def read(self) -> FramePacket | None: ...
    def stop(self) -> None: ...


class OrbbecGemini335Backend:
    """Orbbec Gemini 335 RGB+Depth capture via pyorbbecsdk2 / pyorbbecsdk."""

    def __init__(self, cfg: CameraConfig) -> None:
        self._cfg = cfg
        self._pipeline: object | None = None
        self._ob = None

    def start(self) -> None:
        try:
            import pyorbbecsdk as ob  # type: ignore[import-not-found]
        except ImportError:
            import pyorbbecsdk2 as ob  # type: ignore[import-not-found]

        self._ob = ob
        pipeline = ob.Pipeline()
        config = ob.Config()

        color_profiles = pipeline.get_stream_profile_list(ob.OBSensorType.COLOR_SENSOR)
        color_profile = color_profiles.get_video_stream_profile(
            self._cfg.width, self._cfg.height, ob.OBFormat.BGR, self._cfg.fps
        )
        config.enable_stream(color_profile)

        try:
            depth_profiles = pipeline.get_stream_profile_list(ob.OBSensorType.DEPTH_SENSOR)
            depth_profile = depth_profiles.get_default_video_stream_profile()
            config.enable_stream(depth_profile)
        except Exception as exc:
            logger.warning("Gemini 335 depth stream unavailable, continuing with RGB only: %s", exc)

        pipeline.start(config)
        self._pipeline = pipeline
        logger.info("Orbbec Gemini 335 started (%dx%d@%dfps)", self._cfg.width, self._cfg.height, self._cfg.fps)

    def read(self) -> FramePacket | None:
        if self._pipeline is None:
            return None
        frames = self._pipeline.wait_for_frames(100)  # type: ignore[attr-defined]
        if frames is None:
            return None
        color_frame = frames.get_color_frame()
        if color_frame is None:
            return None

        w = color_frame.get_width()
        h = color_frame.get_height()
        data = np.asanyarray(color_frame.get_data())
        color_bgr = data.reshape((h, w, 3)).copy()

        depth_mm = None
        depth_frame = frames.get_depth_frame()
        if depth_frame is not None:
            dw, dh = depth_frame.get_width(), depth_frame.get_height()
            raw_depth = np.frombuffer(depth_frame.get_data(), dtype=np.uint16).reshape((dh, dw))
            depth_mm = (raw_depth.astype(np.float32) * depth_frame.get_depth_scale()).astype(np.uint16)

        return FramePacket(
            color_bgr=color_bgr,
            depth_mm=depth_mm,
            timestamp=time.monotonic(),
            backend="orbbec",
        )

    def stop(self) -> None:
        if self._pipeline is not None:
            try:
                self._pipeline.stop()  # type: ignore[attr-defined]
            finally:
                self._pipeline = None


class OpenCVUvcBackend:
    """UVC capture with a stable device path and bounded retries."""

    def __init__(self, cfg: CameraConfig) -> None:
        self._cfg = cfg
        self._device = cfg.device_path or cfg.device_index
        self._cap: cv2.VideoCapture | None = None
        self._retry_at = 0.0

    def start(self) -> None:
        self._retry_at = time.monotonic() + 5.0
        cap = cv2.VideoCapture(self._device)
        if not cap.isOpened():
            cap.release()
            raise RuntimeError(f"Cannot open OpenCV video device {self._device}")
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self._cfg.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self._cfg.height)
        cap.set(cv2.CAP_PROP_FPS, self._cfg.fps)
        self._cap = cap
        logger.info("OpenCV UVC camera started (device=%s)", self._device)

    def read(self) -> FramePacket | None:
        if self._cap is None and time.monotonic() >= self._retry_at:
            try:
                self.start()
            except (RuntimeError, cv2.error):
                return None
        cap = self._cap
        if cap is None:
            return None

        ok, frame = cap.read()
        if not ok or frame is None:
            self.stop()
            self._retry_at = time.monotonic() + 5.0
            return None
        if frame.dtype != np.uint8:
            return None
        if frame.ndim == 2 or (frame.ndim == 3 and frame.shape[2] == 1):
            frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
        elif frame.ndim != 3 or frame.shape[2] not in (3, 4):
            return None
        elif frame.shape[2] == 4:
            frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)

        return FramePacket(
            color_bgr=frame,
            depth_mm=None,
            timestamp=time.monotonic(),
            backend="opencv",
        )

    def stop(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None


class MockArenaBackend:
    """Synthetic overhead arena generator with real ArUco tags for offline development."""

    def __init__(self, cfg: CameraConfig) -> None:
        self._cfg = cfg
        self._t0 = time.monotonic()
        self._dict = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, cfg.aruco_dict))

    def start(self) -> None:
        logger.info("Mock overhead camera started (%dx%d)", self._cfg.width, self._cfg.height)

    def _paste_marker(self, canvas: np.ndarray, marker_id: int, cx: int, cy: int, size: int = 44) -> None:
        marker = cv2.aruco.generateImageMarker(self._dict, marker_id, size)
        bgr = cv2.cvtColor(marker, cv2.COLOR_GRAY2BGR)
        pad = 6
        bordered = cv2.copyMakeBorder(bgr, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        h, w = bordered.shape[:2]
        x0, y0 = max(0, cx - w // 2), max(0, cy - h // 2)
        x1, y1 = min(canvas.shape[1], x0 + w), min(canvas.shape[0], y0 + h)
        canvas[y0:y1, x0:x1] = bordered[: y1 - y0, : x1 - x0]

    def read(self) -> FramePacket:
        h, w = self._cfg.height, self._cfg.width
        canvas = np.full((h, w, 3), 235, dtype=np.uint8)
        # Corner markers 10..13
        margin = 60
        self._paste_marker(canvas, 10, margin, h - margin, 48)
        self._paste_marker(canvas, 11, w - margin, h - margin, 48)
        self._paste_marker(canvas, 12, w - margin, margin, 48)
        self._paste_marker(canvas, 13, margin, margin, 48)

        # Synthetic cars A1..A4 + foam/bottle_cap/fishing_net trash items
        t = time.monotonic() - self._t0
        for idx in range(4):
            cx = int(w * (0.14 + 0.16 * idx) + 25 * math.sin(t * 0.7 + idx))
            cy = int(h * (0.30 + 0.12 * (idx % 3)) + 20 * math.cos(t * 0.6 + idx))
            self._paste_marker(canvas, idx + 1, cx, cy, 38)

        # Draw sample blue foam (2pt), yellow bottle_cap (4pt), purple fishing_net (6pt) circles away from car markers
        samples = [
            ((230, 120, 20), (int(w * 0.25), int(h * 0.20))),
            ((230, 120, 20), (int(w * 0.42), int(h * 0.72))),
            ((20, 210, 220), (int(w * 0.68), int(h * 0.16))),
            ((210, 40, 200), (int(w * 0.74), int(h * 0.58))),
        ]
        for bgr, pos in samples:
            cv2.circle(canvas, pos, 12, bgr, -1)

        return FramePacket(
            color_bgr=canvas,
            depth_mm=None,
            timestamp=time.monotonic(),
            backend="mock",
        )

    def stop(self) -> None:
        pass


def create_camera(cfg: CameraConfig) -> CameraBackend:
    if cfg.backend == "orbbec":
        cam = OrbbecGemini335Backend(cfg)
        cam.start()
        return cam
    if cfg.backend == "opencv":
        cam = OpenCVUvcBackend(cfg)
        cam.start()
        return cam
    if cfg.backend == "mock":
        cam = MockArenaBackend(cfg)
        cam.start()
        return cam

    try:
        orbbec = OrbbecGemini335Backend(cfg)
        orbbec.start()
        return orbbec
    except Exception as exc:
        logger.info("Gemini SDK camera unavailable (%s); trying UVC", exc)

    uvc = OpenCVUvcBackend(cfg)
    try:
        uvc.start()
    except (RuntimeError, cv2.error) as exc:
        logger.warning("Live camera unavailable (%s); continuing while UVC reconnects", exc)
    return uvc
