from __future__ import annotations

from dataclasses import dataclass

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


class FieldDetector:
    """Detects ocean trash objects and maps coordinates to A / B / C sorting zones."""

    # Tunable HSV placeholders; replace with BPU/YOLO detector during competition tuning
    DEFAULT_HSV_RANGES: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
        "plastic": ((95, 90, 70), (130, 255, 255)),     # Blue
        "metal": ((20, 100, 90), (35, 255, 255)),       # Yellow
        "hazardous": ((0, 120, 80), (10, 255, 255)),    # Red
    }

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._zone_polys: dict[str, np.ndarray] = {
            name: np.array(zone.polygon, dtype=np.float32)
            for name, zone in config.arena.zones.items()
        }

    def locate_zone(self, x: float, y: float) -> str | None:
        for name, poly in self._zone_polys.items():
            if cv2.pointPolygonTest(poly, (float(x), float(y)), False) >= 0:
                return name
        return None

    def detect_trash(self, frame_bgr: np.ndarray) -> list[TrashItem]:
        img_h, img_w = frame_bgr.shape[:2]
        hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
        items: list[TrashItem] = []

        for trash_type, (low, high) in self.DEFAULT_HSV_RANGES.items():
            mask = cv2.inRange(hsv, np.array(low, dtype=np.uint8), np.array(high, dtype=np.uint8))
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            for cnt in contours:
                area = cv2.contourArea(cnt)
                if area < 250 or area > 40000:
                    continue
                m = cv2.moments(cnt)
                if m["m00"] <= 1e-5:
                    continue
                px = m["m10"] / m["m00"]
                py = m["m01"] / m["m00"]
                wx = round((px / max(1, img_w)) * self._config.arena.width_m, 3)
                wy = round((1.0 - py / max(1, img_h)) * self._config.arena.height_m, 3)
                items.append(
                    TrashItem(
                        trash_type=trash_type,
                        x=wx,
                        y=wy,
                        area_px=float(area),
                        zone=self.locate_zone(wx, wy),
                    )
                )
        return items
