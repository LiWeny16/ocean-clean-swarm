from __future__ import annotations

import math
from time import monotonic

import cv2
import numpy as np

from ocean_board.config import AppConfig
from ocean_board.protocol import CarPoseSnapshot


class MarkerTracker:
    """Resolve car position and heading in the four-corner arena coordinate system."""

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        dict_id = getattr(cv2.aruco, config.camera.aruco_dict)
        self._aruco_dict = cv2.aruco.getPredefinedDictionary(dict_id)
        if hasattr(cv2.aruco, "DetectorParameters"):
            self._params = cv2.aruco.DetectorParameters()
            self._tune_detector_params(self._params)
            self._detector = cv2.aruco.ArucoDetector(self._aruco_dict, self._params)
        else:
            self._params = cv2.aruco.DetectorParameters_create()  # type: ignore[attr-defined]
            self._tune_detector_params(self._params)
            self._detector = None

        self._marker_to_car: dict[int, str] = {
            defn.marker_id: car_id for car_id, defn in config.cars.items()
        }
        self._corner_ids = tuple(config.arena.corner_marker_ids)
        if len(self._corner_ids) != 4 or len(set(self._corner_ids)) != 4:
            raise ValueError("Arena calibration requires four distinct corner IDs")
        if len(self._marker_to_car) != len(config.cars) or set(self._corner_ids) & self._marker_to_car.keys():
            raise ValueError("Each car and arena corner must have a unique marker ID")
        self._homography: np.ndarray | None = None
        self._frame_size: tuple[int, int] | None = None
        self._calibrated_at = 0.0
        self._last_marker_quads: dict[int, np.ndarray] = {}

    @staticmethod
    def _tune_detector_params(params: object) -> None:
        """Improve detection of 20 mm car markers across 1.8m arena views."""
        params.minMarkerPerimeterRate = 0.012  # type: ignore[attr-defined]
        params.adaptiveThreshWinSizeMin = 3  # type: ignore[attr-defined]
        params.adaptiveThreshWinSizeMax = 15  # type: ignore[attr-defined]
        params.adaptiveThreshWinSizeStep = 4  # type: ignore[attr-defined]
        params.perspectiveRemovePixelPerCell = 8  # type: ignore[attr-defined]
        params.minCornerDistanceRate = 0.02  # type: ignore[attr-defined]
        if hasattr(cv2.aruco, "CORNER_REFINE_SUBPIX"):
            params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX  # type: ignore[attr-defined]

    def _detect(self, gray: np.ndarray) -> tuple[list[np.ndarray], np.ndarray | None]:
        if self._detector is not None:
            corners, ids, _ = self._detector.detectMarkers(gray)
        else:
            corners, ids, _ = cv2.aruco.detectMarkers(gray, self._aruco_dict, parameters=self._params)  # type: ignore[attr-defined]
        return corners, ids

    @property
    def calibrated(self) -> bool:
        return self._homography is not None

    def _update_homography(
        self, corners: list[np.ndarray], ids: np.ndarray, now: float
    ) -> None:
        centers: dict[int, np.ndarray] = {}
        for raw_id, points in zip(ids.flatten(), corners):
            marker_id = int(raw_id)
            if marker_id not in self._corner_ids:
                continue
            if marker_id in centers:
                return
            # A quadrilateral's diagonal intersection stays centered under perspective.
            a, b, c, d = np.column_stack((points[0], np.ones(4)))
            center = np.cross(np.cross(a, c), np.cross(b, d))
            if not np.isfinite(center).all() or np.isclose(center[2], 0):
                return
            centers[marker_id] = center[:2] / center[2]

        if len(centers) != 4:
            return
        src = np.array([centers[mid] for mid in self._corner_ids], dtype=np.float32)
        if not cv2.isContourConvex(src) or cv2.contourArea(src) < 1.0:
            return

        arena = self._config.arena
        left, bottom, right, top = self._config.camera.corner_marker_rect_m or (
            0.0,
            0.0,
            arena.width_m,
            arena.height_m,
        )
        dst = np.array(
            [[left, bottom], [right, bottom], [right, top], [left, top]],
            dtype=np.float32,
        )
        transform = cv2.getPerspectiveTransform(src, dst)
        if np.isfinite(transform).all() and np.linalg.matrix_rank(transform) == 3:
            self._homography = transform
            self._calibrated_at = now

    def exclusion_polygons(self, poses: dict[str, CarPoseSnapshot] | None = None) -> list[np.ndarray]:
        """Return pixel polygons covering corner marker cards and visible car footprints."""
        transform = self._homography
        if transform is None:
            return []
        try:
            inv = np.linalg.inv(transform)
        except np.linalg.LinAlgError:
            return []

        polys: list[np.ndarray] = []
        # Mask corner marker cards (~4.5 cm half-size around each corner marker center)
        for mid in self._corner_ids:
            quad = self._last_marker_quads.get(mid)
            if quad is None:
                continue
            center = quad.mean(axis=0)
            expanded = center + (quad - center) * 2.4
            polys.append(expanded.astype(np.int32))

        # Mask visible car roof markers and projected car bodies
        car_half = self._config.penalty.car_size_m / 2 + 0.008
        for car_id, defn in self._config.cars.items():
            quad = self._last_marker_quads.get(defn.marker_id)
            if quad is not None:
                center = quad.mean(axis=0)
                polys.append((center + (quad - center) * 1.4).astype(np.int32))
            if poses and (pose := poses.get(car_id)) and pose.visible:
                ang = math.radians(pose.yaw_deg)
                c, s = math.cos(ang), math.sin(ang)
                local = np.array(
                    [[-car_half, -car_half], [car_half, -car_half], [car_half, car_half], [-car_half, car_half]],
                    dtype=np.float32,
                )
                rot = np.array([[c, s], [-s, c]], dtype=np.float32)
                world_box = (local @ rot) + np.array([pose.x, pose.y], dtype=np.float32)
                px_box = cv2.perspectiveTransform(world_box.reshape(1, -1, 2), inv)[0]
                polys.append(px_box.astype(np.int32))
        return polys

    def pixel_to_world(self, px: float, py: float, img_w: int, img_h: int) -> tuple[float, float]:
        if self._homography is None or (
            self._frame_size is not None and self._frame_size != (img_w, img_h)
        ):
            raise ValueError("Arena coordinates require a calibrated frame")
        pt = np.array([[[px, py]]], dtype=np.float32)
        x, y = cv2.perspectiveTransform(pt, self._homography)[0][0]
        return round(float(x), 3), round(float(y), 3)

    def track(self, frame_bgr: np.ndarray) -> dict[str, CarPoseSnapshot]:
        img_h, img_w = frame_bgr.shape[:2]
        frame_size = (img_w, img_h)
        now = monotonic()
        if (
            self._frame_size != frame_size
            or now - self._calibrated_at > self._config.camera.calibration_max_age_s
        ):
            self._homography = None
        self._frame_size = frame_size

        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        corners, ids = self._detect(gray)
        self._last_marker_quads = (
            {int(rid): pts[0].copy() for rid, pts in zip(ids.flatten(), corners)}
            if ids is not None
            else {}
        )
        if ids is not None:
            self._update_homography(corners, ids, now)

        poses = {car_id: CarPoseSnapshot(visible=False) for car_id in self._config.cars}
        transform = self._homography
        if ids is None or transform is None:
            return poses

        cam_cfg = self._config.camera
        for raw_id, points in zip(ids.flatten(), corners):
            car_id = self._marker_to_car.get(int(raw_id))
            if car_id is None:
                continue
            world_corners = cv2.perspectiveTransform(points, transform)[0]
            center = world_corners.mean(axis=0)
            forward = world_corners[:2].mean(axis=0) - center
            center = center * cam_cfg.roof_scale + cam_cfg.roof_offset_m
            poses[car_id] = CarPoseSnapshot(
                x=round(float(center[0]), 3),
                y=round(float(center[1]), 3),
                yaw_deg=round(math.degrees(math.atan2(forward[1], forward[0])), 1),
                visible=True,
            )
        return poses
