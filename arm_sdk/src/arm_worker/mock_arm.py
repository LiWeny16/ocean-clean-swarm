from __future__ import annotations

import argparse
import asyncio
import logging
from typing import Any

from arm_worker.client_template import ArmWsRunner, DualArmHandler

logger = logging.getLogger(__name__)


class MockDualArmHandler(DualArmHandler):
    """Simulates PiPER-X and Qingyu A03 delays for concurrent integration testing."""

    async def handle_piper_x(self, action: str, params: dict[str, Any]) -> str:
        logger.info("[MOCK PiPER-X] action=%s params=%s", action, params)
        if action == "spawn_trash":
            trash_type = params.get("trash_type", "")
            if trash_type not in ("foam", "bottle_cap", "fishing_net"):
                raise ValueError("Unsupported trash category")
            pose = params.get("target_pose", {})
            await asyncio.sleep(0.25)
            return f"mock piper_x spawned {trash_type} at ({pose.get('x', 0):.2f}, {pose.get('y', 0):.2f})"
        await asyncio.sleep(1.2)
        return f"mock piper_x completed {action}"

    async def handle_a03(self, action: str, params: dict[str, Any]) -> str:
        logger.info("[MOCK A03] action=%s params=%s", action, params)
        await asyncio.sleep(1.0)
        return f"mock a03 completed {action}"


def cli() -> None:
    parser = argparse.ArgumentParser(description="Mock Dual Arm Worker for Ocean Clean Swarm")
    parser.add_argument("--hub", default="ws://192.168.1.221:8765/ws/arm")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    runner = ArmWsRunner(args.hub, MockDualArmHandler())
    try:
        asyncio.run(runner.run_forever())
    except KeyboardInterrupt:
        pass
