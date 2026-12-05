from __future__ import annotations

import math
import random
from dataclasses import dataclass

import cv2
import numpy as np

from ocean_board.config import AppConfig


@dataclass
class TrashItem:
    trash_type: str  # "plastic" | "net" | "bonus"
    x: float
    y: float
    area_px: float
    zone: str | None = None
    multiplier: int = 1


class FieldDetector:
    """Detects ocean trash (plastic / net / bonus), checks nested A/B/C zones, and danger overlap."""

    # Blue=plastic(1pt), Yellow/Green=net(2pt), Purple/Magenta=bonus(4pt pushed by A5)
    DEFAULT_HSV_RANGES: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
        "plastic": ((95, 90, 70), (130, 255, 255)),
        "net": ((22, 90, 80), (45, 255, 255)),
        "bonus": ((135, 90, 80), (165, 255, 255)),
    }

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._zone_polys: list[tuple[str, int, np.ndarray]] = sorted(
            [
                (name, zone.multiplier, np.array(zone.polygon, dtype=np.float32))
                for name, zone in config.arena.zones.items()
            ],
            key=lambda item: item[1],
            reverse=True,
        )

    def locate_zone(self, x: float, y: float) -> tuple[str | None, int]:
        """Returns (zone_name, multiplier) preferring the highest nested tier (C > B > A)."""
        for name, mult, poly in self._zone_polys:
            if cv2.pointPolygonTest(poly, (float(x), float(y)), False) >= 0:
                return name, mult
        return None, 1

    def point_in_danger(self, x: float, y: float) -> bool:
        arena = self._config.arena
        if y < arena.buoy_y_min or y > arena.buoy_y_max:
            return True
        if x < 0.0 or x > arena.width_m:
            return True
        wp = arena.whirlpool
        nx = (x - wp.cx) / max(1e-4, wp.rx)
        ny = (y - wp.cy) / max(1e-4, wp.ry)
        return (nx * nx + ny * ny) <= 1.0

    def danger_overlap_ratio(self, cx: float, cy: float, car_size_m: float | None = None) -> float:
        """Estimates fraction of car footprint inside whirlpool or outside buoy bounds."""
        size = car_size_m or self._config.penalty.car_size_m
        half = size * 0.5
        steps = (-0.8, -0.4, 0.0, 0.4, 0.8)
        hits = 0
        total = len(steps) * len(steps)
        for sx in steps:
            for sy in steps:
                if self.point_in_danger(cx + sx * half, cy + sy * half):
                    hits += 1
        return hits / total

    def point_in_island(self, x: float, y: float, margin: float = 0.0) -> bool:
        for isl in self._config.arena.islands:
            x0, y0, x1, y1 = isl.rect
            if (x0 - margin) <= x <= (x1 + margin) and (y0 - margin) <= y <= (y1 + margin):
                return True
        return False

    def sample_safe_drop_point(
        self,
        occupied_cars: list[tuple[float, float]],
        rng: random.Random | None = None,
    ) -> tuple[float, float]:
        """Finds a safe random spawn point avoiding scoring zones, islands, whirlpool, and cars."""
        gen = rng or random.Random()
        arena = self._config.arena
        hx0, hy0, hx1, hy1 = arena.harbor_rect
        for _ in range(120):
            x = round(gen.uniform(0.20, 1.35), 3)
            y = round(gen.uniform(arena.buoy_y_min + 0.06, arena.buoy_y_max - 0.06), 3)
            if hx0 <= x <= hx1 + 0.05 and hy0 <= y <= hy1:
                continue
            if self.point_in_danger(x, y) or self.point_in_island(x, y, margin=0.05):
                continue
            zone, _ = self.locate_zone(x, y)
            if zone is not None:
                continue
            if any(math.hypot(x - cx, y - cy) < 0.12 for cx, cy in occupied_cars):
                continue
            return x, y
        return 0.65, 0.45

    def detect_trash(self, frame_bgr: np.ndarray) -> list[TrashItem]:
        img_h, img_w = frame_bgr.shape[:2]
        hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
        items: list[TrashItem] = []

        for trash_type, (low, high) in self.DEFAULT_HSV_RANGES.items():
            mask = cv2.inRange(hsv, np.array(low, dtype=np.uint8), np.array(high, dtype=np.uint8))
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            for cnt in contours:
                area = cv2.contourArea(cnt)
                if area < 140 or area > 40000:
                    continue
                m = cv2.moments(cnt)
                if m["m00"] <= 1e-5:
                    continue
                px = m["m10"] / m["m00"]
                py = m["m01"] / m["m00"]
                wx = round((px / max(1, img_w)) * self._config.arena.width_m, 3)
                wy = round((1.0 - py / max(1, img_h)) * self._config.arena.height_m, 3)
                zone, mult = self.locate_zone(wx, wy)
                items.append(
                    TrashItem(
                        trash_type=trash_type,
                        x=wx,
                        y=wy,
                        area_px=float(area),
                        zone=zone,
                        multiplier=mult,
                    )
                )
        return items
