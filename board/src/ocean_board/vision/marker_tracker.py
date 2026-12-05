from __future__ import annotations

import math

import cv2
import numpy as np

from ocean_board.config import AppConfig
from ocean_board.protocol import CarPoseSnapshot


class MarkerTracker:
    """Tracks 2cm x 2cm overhead ArUco tags for A1..A5 and arena corner homography."""

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        dict_id = getattr(cv2.aruco, config.camera.aruco_dict)
        self._aruco_dict = cv2.aruco.getPredefinedDictionary(dict_id)
        if hasattr(cv2.aruco, "DetectorParameters"):
            self._params = cv2.aruco.DetectorParameters()
            self._detector = cv2.aruco.ArucoDetector(self._aruco_dict, self._params)
        else:
            self._params = cv2.aruco.DetectorParameters_create()  # type: ignore[attr-defined]
            self._detector = None

        self._marker_to_car: dict[int, str] = {
            defn.marker_id: car_id for car_id, defn in config.cars.items()
        }
        self._homography: np.ndarray | None = None

    def _detect(self, gray: np.ndarray) -> tuple[list[np.ndarray], np.ndarray | None]:
        if self._detector is not None:
            corners, ids, _ = self._detector.detectMarkers(gray)
        else:
            corners, ids, _ = cv2.aruco.detectMarkers(gray, self._aruco_dict, parameters=self._params)  # type: ignore[attr-defined]
        return corners, ids

    def _update_homography(self, corners: list[np.ndarray], ids: np.ndarray | None) -> None:
        if ids is None:
            return
        corner_ids = self._config.arena.corner_marker_ids
        if len(corner_ids) != 4:
            return

        id_to_center: dict[int, np.ndarray] = {}
        for idx, marker_id in enumerate(ids.flatten()):
            if int(marker_id) in corner_ids:
                pts = corners[idx][0]
                id_to_center[int(marker_id)] = pts.mean(axis=0)

        if len(id_to_center) != 4:
            return

        w = self._config.arena.width_m
        h = self._config.arena.height_m
        src_pts = np.array([id_to_center[mid] for mid in corner_ids], dtype=np.float32)
        dst_pts = np.array([[0.0, 0.0], [w, 0.0], [w, h], [0.0, h]], dtype=np.float32)
        mat, _ = cv2.findHomography(src_pts, dst_pts)
        if mat is not None:
            self._homography = mat

    def _px_to_world(self, px: float, py: float, img_w: int, img_h: int) -> tuple[float, float]:
        if self._homography is not None:
            pt = np.array([[[px, py]]], dtype=np.float32)
            mapped = cv2.perspectiveTransform(pt, self._homography)[0][0]
            return round(float(mapped[0]), 3), round(float(mapped[1]), 3)

        # Fallback linear mapping before corner calibration is visible
        wx = (px / max(1, img_w)) * self._config.arena.width_m
        wy = (1.0 - py / max(1, img_h)) * self._config.arena.height_m
        return round(wx, 3), round(wy, 3)

    def track(self, frame_bgr: np.ndarray) -> dict[str, CarPoseSnapshot]:
        img_h, img_w = frame_bgr.shape[:2]
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        corners, ids = self._detect(gray)
        self._update_homography(corners, ids)

        poses: dict[str, CarPoseSnapshot] = {
            car_id: CarPoseSnapshot(visible=False) for car_id in self._config.cars
        }
        if ids is None:
            return poses

        for idx, raw_id in enumerate(ids.flatten()):
            car_id = self._marker_to_car.get(int(raw_id))
            if not car_id:
                continue
            pts = corners[idx][0]  # TL, TR, BR, BL in marker frame
            center = pts.mean(axis=0)
            # Top edge midpoint (between corner 0 and 1) defines forward direction
            front_mid = (pts[0] + pts[1]) * 0.5
            dx = float(front_mid[0] - center[0])
            dy = float(-(front_mid[1] - center[1]))  # image y points down -> invert for world +Y
            yaw_deg = round(math.degrees(math.atan2(dy, dx)), 1)
            wx, wy = self._px_to_world(float(center[0]), float(center[1]), img_w, img_h)
            poses[car_id] = CarPoseSnapshot(x=wx, y=wy, yaw_deg=yaw_deg, visible=True)

        return poses
