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

    def detect_trash(self, frame_bgr: np.ndarray) -> list[TrashItem]:
        img_h, img_w = frame_bgr.shape[:2]
        hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
        items = []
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
                m = cv2.moments(cnt)
                if m["m00"] <= 1e-5:
                    continue
                px, py = m["m10"] / m["m00"], m["m01"] / m["m00"]
                if self._pixel_to_world:
                    wx, wy = self._pixel_to_world(px, py, img_w, img_h)
                else:
                    wx, wy = (
                        px / img_w * self._config.arena.width_m,
                        (1 - py / img_h) * self._config.arena.height_m,
                    )
                if self.point_in_solid(wx, wy) or self.point_in_danger(wx, wy):
                    continue
                zone = self.locate_zone(wx, wy)
                items.append(
                    TrashItem(
                        trash_type,
                        wx,
                        wy,
                        float(area),
                        zone,
                        self.zone_score(trash_type, zone),
                    )
                )
        return items
