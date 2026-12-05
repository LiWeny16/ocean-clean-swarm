from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from ocean_board.config import AppConfig
from ocean_board.game.ai_bot import AIBotController
from ocean_board.hub.arm_bridge import ArmBridge
from ocean_board.hub.dog_bridge import DogBridge
from ocean_board.hub.fleet_manager import FleetManager
from ocean_board.hub.ws_server import HubWsServer
from ocean_board.vision.camera import CameraBackend
from ocean_board.vision.field_detector import FieldDetector, TrashItem
from ocean_board.vision.marker_tracker import MarkerTracker

logger = logging.getLogger(__name__)


class GameEngine:
    """Coordinates overhead vision, 5-car fleet, A5 AI bot, dual arms, robot dog, and ABC scoring."""

    def __init__(
        self,
        config: AppConfig,
        camera: CameraBackend,
        fleet: FleetManager,
        arm_bridge: ArmBridge,
        dog_bridge: DogBridge | None = None,
    ) -> None:
        self._config = config
        self._camera = camera
        self._fleet = fleet
        self._arm_bridge = arm_bridge
        self._dog_bridge = dog_bridge or DogBridge(config)
        self._tracker = MarkerTracker(config)
        self._detector = FieldDetector(config)
        self._ai_bot = AIBotController(config, car_id="A5")

        self.match_state: str = "running"
        self.scores: dict[str, int] = {"A": 0, "B": 0, "C": 0, "total": 0}
        self._latest_trash: list[TrashItem] = []

    def build_arena_state(self, bound_car: str | None = None) -> dict[str, Any]:
        return {
            "type": "arena_state",
            "ts": round(time.time(), 3),
            "match_state": self.match_state,
            "scores": self.scores,
            "bound_car": bound_car,
            "cars": self._fleet.snapshot(),
            "arms": self._arm_bridge.snapshot(),
            "dog": self._dog_bridge.snapshot(),
            "trash_count": len(self._latest_trash),
        }

    async def apply_penalty(self, zone: str, points: int = 5, taunt: bool = True) -> None:
        self.scores[zone] = max(0, self.scores.get(zone, 0) - points)
        self.scores["total"] = sum(self.scores[z] for z in ("A", "B", "C"))
        await self._dog_bridge.react("taunt" if taunt else "sad")

    async def trigger_arm_sort(self, arm_id: str, trash_type: str, target_zone: str) -> None:
        res = await self._arm_bridge.dispatch_task(
            arm_id=arm_id,
            action="sort_trash",
            params={"trash_type": trash_type, "target_zone": target_zone},
            timeout_s=15.0,
        )
        if res.status == "succeeded" and target_zone in self._config.arena.zones:
            pts = self._config.arena.zones[target_zone].points_awarded
            self.scores[target_zone] = self.scores.get(target_zone, 0) + pts
            self.scores["total"] = sum(self.scores[z] for z in ("A", "B", "C"))
            logger.info("Zone %s +%d pts (total=%d)", target_zone, pts, self.scores["total"])
            await self._dog_bridge.react("scored", text=f"太棒了！{target_zone}区加{pts}分！")
        elif res.status == "failed":
            await self._dog_bridge.react("sad")

    async def run(self, hub: HubWsServer, stop_event: asyncio.Event) -> None:
        loop_dt = 1.0 / max(1.0, self._config.game.loop_hz)
        bcast_dt = 1.0 / max(1.0, self._config.game.state_broadcast_hz)
        last_bcast = 0.0

        while not stop_event.is_set():
            tick_start = time.monotonic()

            pkt = await asyncio.to_thread(self._camera.read)
            if pkt is not None:
                poses = self._tracker.track(pkt.color_bgr)
                for car_id, pose in poses.items():
                    self._fleet.update_pose(car_id, pose)
                self._latest_trash = self._detector.detect_trash(pkt.color_bgr)

            # Drive A5 AI bot if online
            ai_slot = self._fleet.get_slot("A5")
            if ai_slot and ai_slot.online and self.match_state == "running":
                ax, ay = self._ai_bot.compute_motion(ai_slot.pose, self._latest_trash)
                if (ax, ay) != (0.0, 0.0) or ai_slot.last_motion != (0.0, 0.0):
                    await self._fleet.send_move("A5", ax, ay, source="ai_bot")

            await self._fleet.watchdog_tick()

            now = time.monotonic()
            if (now - last_bcast) >= bcast_dt:
                await hub.broadcast_app_state()
                last_bcast = now

            elapsed = time.monotonic() - tick_start
            sleep_for = max(0.005, loop_dt - elapsed)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=sleep_for)
            except asyncio.TimeoutError:
                pass
