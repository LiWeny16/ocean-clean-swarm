from __future__ import annotations

import math

from ocean_board.config import AppConfig
from ocean_board.protocol import CarPoseSnapshot
from ocean_board.vision.field_detector import TrashItem


class AIBotController:
    """Proportional steering skeleton for A5 (AI-controlled SparkBot)."""

    def __init__(self, config: AppConfig, car_id: str = "A5") -> None:
        self._config = config
        self.car_id = car_id
        self.enabled: bool = True

    def compute_motion(
        self,
        pose: CarPoseSnapshot,
        trash_items: list[TrashItem],
    ) -> tuple[float, float]:
        if not self.enabled or not pose.visible:
            return 0.0, 0.0

        # Pick nearest unsorted trash outside A/B/C zones
        candidates = [item for item in trash_items if item.zone is None]
        if not candidates:
            return 0.0, 0.0

        target = min(candidates, key=lambda t: math.hypot(t.x - pose.x, t.y - pose.y))
        dx = target.x - pose.x
        dy = target.y - pose.y
        dist = math.hypot(dx, dy)
        if dist < 0.06:
            return 0.0, 0.35

        desired_yaw = math.degrees(math.atan2(dy, dx))
        err_deg = (desired_yaw - pose.yaw_deg + 180.0) % 360.0 - 180.0

        steer = max(-0.85, min(0.85, err_deg / 60.0))
        forward = 0.55 if abs(err_deg) < 45.0 else 0.15
        return round(steer, 2), round(forward, 2)
