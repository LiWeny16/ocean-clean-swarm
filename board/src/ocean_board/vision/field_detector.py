from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Callable

import cv2
import numpy as np

from ocean_board.config import AppConfig


@dataclass
class TrashItem:
    trash_type: str
    x: float
    y: float
    area_px: float
    zone: str | None = None
    potential_points: int = 0
    footprint: tuple[tuple[float, float], ...] = ()


class FieldDetector:
    """Category recycling, calibrated positions, and oriented footprint geometry.

    HSV colours are demo fiducials, not a semantic classifier for real materials.
    Real props require calibrated colour tags or an external object detector.
    """

    DEFAULT_HSV_RANGES = {
        "foam": ((95, 90, 70), (130, 255, 255)),
        "bottle_cap": ((22, 90, 80), (45, 255, 255)),
        "fishing_net": ((135, 90, 80), (165, 255, 255)),
    }

    def __init__(
        self, config: AppConfig, pixel_to_world: Callable | None = None
    ) -> None:
        self._config = config
        self._pixel_to_world = pixel_to_world
        wp = config.arena.whirlpool
        angles = np.linspace(0, 2 * math.pi, 1024, endpoint=False)
        sin = np.sin(angles)
        vertical_radius = np.where(sin < 0, wp.lower_ry or wp.ry, wp.ry)
        self.whirlpool_polygon = np.column_stack(
            (wp.cx + wp.rx * np.cos(angles), wp.cy + vertical_radius * sin)
        ).astype(np.float32)

    @staticmethod
    def _contains(rect: tuple, x: float, y: float) -> bool:
        x0, y0, x1, y1 = rect
        # The print map uses min-inclusive/max-exclusive top-left coordinates.
        # Inverted Y becomes min-exclusive/max-inclusive in runtime coordinates.
        return x0 <= x < x1 and y0 < y <= y1

    def locate_zone(self, x: float, y: float) -> str | None:
        zones = self._config.arena.zones
        for name, zone in zones.items():
            if self._contains(zone.rect, x, y) and not any(
                self._contains(zones[e].rect, x, y) for e in zone.exclude
            ):
                return name
        return None

    def locate_footprint_zone(
        self,
        footprint: tuple[tuple[float, float], ...] | list[tuple[float, float]],
        cx: float,
        cy: float,
    ) -> str | None:
        """Require 100% of a trash item's world-projected contour to lie inside one zone."""
        center_zone = self.locate_zone(cx, cy)
        if center_zone is None or not self._config.game.require_full_containment or not footprint:
            return center_zone
        if all(self.locate_zone(vx, vy) == center_zone for vx, vy in footprint):
            return center_zone
        return None

    def zone_score(self, trash_type: str, zone_name: str | None) -> int:
        z = self._config.arena.zones.get(zone_name or "")
        return z.score if z and z.trash_type == trash_type else 0

    def point_in_danger(self, x: float, y: float) -> bool:
        a = self._config.arena
        wp = a.whirlpool
        radius_y = (wp.lower_ry or wp.ry) if y < wp.cy else wp.ry
        return (
            y < a.buoy_y_min
            or y > a.buoy_y_max
            or (((x - wp.cx) / wp.rx) ** 2 + ((y - wp.cy) / radius_y) ** 2 <= 1)
        )

    def danger_overlap_ratio(
        self,
        cx: float,
        cy: float,
        car_size_m: float | None = None,
        yaw_deg: float = 0.0,
    ) -> float:
        """Max overlap with each hazard; exact line clipping, 1024-edge ellipse.

        A boundary must individually cover 30% (19.2 cm² of the 8 × 8 cm car).
        """
        size = car_size_m or self._config.penalty.car_size_m
        car = cv2.boxPoints(((cx, cy), (size, size), yaw_deg)).astype(np.float32)
        a = self._config.arena
        span = max(abs(cx), abs(cy), a.width_m, a.height_m) + size + 1
        hazards = [
            self.whirlpool_polygon,
            np.array(
                [
                    [-span, -span],
                    [span, -span],
                    [span, a.buoy_y_min],
                    [-span, a.buoy_y_min],
                ],
                np.float32,
            ),
            np.array(
                [
                    [-span, a.buoy_y_max],
                    [span, a.buoy_y_max],
                    [span, span],
                    [-span, span],
                ],
                np.float32,
            ),
        ]
        # OpenCV uses an absolute tolerance for nearly parallel polygon edges.
        # In metres it can drop part of the overlap at the measured whirlpool edge.
        car_mm = car * 1000
        area_mm2 = max(cv2.intersectConvexConvex(car_mm, h * 1000)[0] for h in hazards)
        return min(1.0, max(0.0, area_mm2 / (size * 1000) ** 2))

    def point_in_island(self, x: float, y: float, margin: float = 0.0) -> bool:
        return any(
            x0 - margin <= x <= x1 + margin and y0 - margin <= y <= y1 + margin
            for x0, y0, x1, y1 in (i.rect for i in self._config.arena.islands)
        )

    def point_in_solid(self, x: float, y: float, margin: float = 0.0) -> bool:
        x0, y0, x1, y1 = self._config.arena.arm_zone_rect
        return self.point_in_island(x, y, margin) or (
            x0 - margin <= x <= x1 + margin and y0 - margin <= y <= y1 + margin
        )

    def is_safe_drop(
        self, x: float, y: float, occupied: list[tuple[float, float]]
    ) -> bool:
        a = self._config.arena
        hx0, hy0, hx1, hy1 = a.harbor_rect
        return (
            0.06 <= x <= a.width_m - 0.06
            and a.buoy_y_min + 0.06 <= y <= a.buoy_y_max - 0.06
            and not (hx0 - 0.05 <= x <= hx1 + 0.05 and hy0 - 0.05 <= y <= hy1 + 0.05)
            and self.danger_overlap_ratio(x, y, 0.10) == 0
            and not self.point_in_solid(x, y, 0.05)
            and self.locate_zone(x, y) is None
            and all(math.hypot(x - cx, y - cy) >= 0.12 for cx, cy in occupied)
        )

    def sample_safe_drop_point(
        self, occupied_cars: list[tuple[float, float]], rng: random.Random | None = None
    ) -> tuple[float, float]:
        gen = rng or random.Random()
        # Only hardware-calibrated presets, shuffled and rechecked for every placement.
        candidates = list(self._config.arms.safe_drop_points)
        gen.shuffle(candidates)
        for x, y in candidates:
            if self.is_safe_drop(x, y, occupied_cars):
                return x, y
        raise ValueError("No clear calibrated arm drop point")

    def _pixel_pt_to_world(self, px: float, py: float, img_w: int, img_h: int) -> tuple[float, float]:
        if self._pixel_to_world:
            return self._pixel_to_world(px, py, img_w, img_h)
        return (
            px / img_w * self._config.arena.width_m,
            (1 - py / img_h) * self._config.arena.height_m,
        )

    def _build_item(
        self,
        trash_type: str,
        contour: np.ndarray,
        area: float,
        img_w: int,
        img_h: int,
    ) -> TrashItem | None:
        m = cv2.moments(contour)
        if m["m00"] <= 1e-5:
            return None
        px, py = m["m10"] / m["m00"], m["m01"] / m["m00"]
        wx, wy = self._pixel_pt_to_world(px, py, img_w, img_h)
        if self.point_in_solid(wx, wy) or self.point_in_danger(wx, wy):
            return None
        hull = cv2.convexHull(contour).reshape(-1, 2)
        footprint = tuple(
            self._pixel_pt_to_world(float(pt[0]), float(pt[1]), img_w, img_h)
            for pt in hull
        )
        zone = self.locate_footprint_zone(footprint, wx, wy)
        return TrashItem(
            trash_type,
            wx,
            wy,
            float(area),
            zone,
            self.zone_score(trash_type, zone),
            footprint=footprint,
        )

    def _use_fiducial_profile(self, frame_bgr: np.ndarray) -> bool:
        profile = self._config.camera.detector_profile
        if profile == "fiducial":
            return True
        if profile == "real":
            return False
        if self._config.camera.backend == "mock":
            return True
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        return float(np.median(gray)) < 15.0

    def detect_trash(
        self,
        frame_bgr: np.ndarray,
        excluded_polys: list[np.ndarray] | None = None,
    ) -> list[TrashItem]:
        img_h, img_w = frame_bgr.shape[:2]
        hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
        if self._use_fiducial_profile(frame_bgr):
            items: list[TrashItem] = []
            for trash_type, (low, high) in self.DEFAULT_HSV_RANGES.items():
                mask = cv2.inRange(
                    hsv, np.array(low, dtype=np.uint8), np.array(high, dtype=np.uint8)
                )
                contours, _ = cv2.findContours(
                    mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
                )
                for cnt in contours:
                    area = cv2.contourArea(cnt)
                    if area < 140 or area > 40000:
                        continue
                    item = self._build_item(trash_type, cnt, area, img_w, img_h)
                    if item is not None:
                        items.append(item)
            return items
        return self._detect_real_props(hsv, img_w, img_h, excluded_polys)

    def _detect_real_props(
        self,
        hsv: np.ndarray,
        img_w: int,
        img_h: int,
        excluded_polys: list[np.ndarray] | None = None,
    ) -> list[TrashItem]:
        """Detect real physical foam blocks, bottle caps, and fishing-net balls."""
        items: list[TrashItem] = []
        valid_mask = np.full((img_h, img_w), 255, dtype=np.uint8)
        if excluded_polys:
            for poly in excluded_polys:
                if len(poly) >= 3:
                    cv2.fillPoly(valid_mask, [poly.astype(np.int32)], 0)

        k3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        k5 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))

        # 1. Yellow-green fishing-net balls; A_top mat (>10k px) is excluded by area <= 3200.
        yg_raw = cv2.inRange(hsv, np.array([22, 60, 100], np.uint8), np.array([45, 185, 230], np.uint8))
        yg_mask = cv2.bitwise_and(yg_raw, valid_mask)
        yg_mask = cv2.morphologyEx(yg_mask, cv2.MORPH_OPEN, k3)
        yg_mask = cv2.morphologyEx(yg_mask, cv2.MORPH_CLOSE, k3)
        yg_contours, _ = cv2.findContours(yg_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        yg_claimed = np.zeros((img_h, img_w), dtype=np.uint8)
        for cnt in yg_contours:
            area = cv2.contourArea(cnt)
            if not (200 <= area <= 3200):
                continue
            hull_area = cv2.contourArea(cv2.convexHull(cnt))
            if hull_area <= 1e-5 or (area / hull_area) < 0.72:
                continue
            cv2.drawContours(yg_claimed, [cnt], -1, 255, -1)
            item = self._build_item("fishing_net", cnt, area, img_w, img_h)
            if item is not None:
                items.append(item)

        # 2. Bright white foam blocks vs white+green-logo bottle caps.
        white_raw = cv2.inRange(hsv, np.array([0, 0, 190], np.uint8), np.array([179, 85, 255], np.uint8))
        # Leaf-green cap logos sit in H=31..74, staying clear of the cyan/teal A_top mat (H~85..95).
        cap_green_raw = cv2.inRange(hsv, np.array([31, 38, 65], np.uint8), np.array([74, 255, 255], np.uint8))
        cap_green = cv2.bitwise_and(cap_green_raw, cv2.bitwise_not(yg_claimed))

        # Use opening only (avoid MORPH_CLOSE k5) so adjacent foams never bridge or trap mat pixels.
        merged = cv2.bitwise_and(cv2.bitwise_or(white_raw, cap_green), valid_mask)
        merged = cv2.morphologyEx(merged, cv2.MORPH_OPEN, k3)
        wc_contours, _ = cv2.findContours(merged, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for cnt in wc_contours:
            area = cv2.contourArea(cnt)
            if not (220 <= area <= 3800):
                continue
            hull_area = cv2.contourArea(cv2.convexHull(cnt))
            if hull_area <= 1e-5:
                continue
            solidity = area / hull_area
            if solidity < 0.65:
                continue
            x, y, w, h = cv2.boundingRect(cnt)
            roi_mask = np.zeros((h, w), dtype=np.uint8)
            cv2.drawContours(roi_mask, [cnt - [x, y]], -1, 255, -1)
            roi_nonzero = roi_mask > 0
            g_px = int(np.sum(roi_nonzero & (cap_green[y : y + h, x : x + w] > 0)))
            w_px = int(np.sum(roi_nonzero & (white_raw[y : y + h, x : x + w] > 0)))
            g_ratio = g_px / area
            w_ratio = w_px / area
            if g_px >= 35 and 0.035 <= g_ratio <= 0.45 and w_ratio >= 0.38 and area <= 1450:
                kind = "bottle_cap"
            elif area >= 380 and solidity >= 0.65 and w_ratio >= 0.65 and g_px < 35:
                kind = "foam"
            else:
                continue
            item = self._build_item(kind, cnt, area, img_w, img_h)
            if item is not None and 0.0 <= item.x <= self._config.arena.width_m:
                items.append(item)

        return items
