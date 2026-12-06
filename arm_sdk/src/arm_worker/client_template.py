from __future__ import annotations

import argparse
import asyncio
import json
import logging
import time
from typing import Any, Awaitable, Callable

import websockets

logger = logging.getLogger(__name__)

ArmCallback = Callable[[str, dict[str, Any]], Awaitable[str]]


class DualArmHandler:
    """Replace the stub methods below with real PiPER-X and Qingyu A03 SDK calls."""

    async def handle_piper_x(self, action: str, params: dict[str, Any]) -> str:
        logger.info("[PiPER-X] Executing action=%s params=%s", action, params)
        if action == "spawn_trash":
            trash_type = params.get("trash_type", "")
            if trash_type not in ("foam", "bottle_cap", "fishing_net"):
                raise ValueError("Unsupported trash category")
            pose = params.get("target_pose", {})
            logger.info("[PiPER-X] Spawning %s at (x=%.3f, y=%.3f, z=%.3f)", trash_type, float(pose.get("x", 0.0)), float(pose.get("y", 0.0)), float(pose.get("z", 0.05)))
        # Implement placement and a confirmed safe home pose in the hardware adapter.
        raise NotImplementedError("PiPER-X hardware adapter not configured; use MockDualArmHandler for simulation")

    async def handle_a03(self, action: str, params: dict[str, Any]) -> str:
        logger.info("[Qingyu A03] Executing action=%s params=%s", action, params)
        # TODO: Call Qingyu A03 flexible arm SDK here
        await asyncio.sleep(0.5)
        return f"a03 finished {action}"

    async def on_estop(self, arm_id: str) -> None:
        logger.warning("[%s] E-STOP triggered!", arm_id)


class ArmWsRunner:
    """Connects to RDK S100 Hub (/ws/arm), handles task lifecycle, acks, and reconnects."""

    def __init__(
        self,
        hub_url: str,
        handler: DualArmHandler,
        arms: list[str] | None = None,
    ) -> None:
        self._hub_url = hub_url
        self._handler = handler
        self._arms = arms or ["piper_x", "a03"]
        self._running_tasks: dict[str, asyncio.Task[None]] = {}

    async def _send_json(self, ws: Any, payload: dict[str, Any]) -> None:
        await ws.send(json.dumps(payload, ensure_ascii=False))

    async def _execute(self, ws: Any, cmd: dict[str, Any]) -> None:
        task_id = cmd["task_id"]
        arm_id = cmd["arm_id"]
        action = cmd["action"]
        params = cmd.get("params") or {}

        await self._send_json(
            ws,
            {
                "type": "arm_state",
                "arm_id": arm_id,
                "state": "busy",
                "current_task_id": task_id,
            },
        )
        t0 = time.monotonic()
        try:
            if arm_id == "piper_x":
                msg = await self._handler.handle_piper_x(action, params)
            elif arm_id == "a03":
                msg = await self._handler.handle_a03(action, params)
            else:
                raise ValueError(f"Unsupported arm_id: {arm_id}")
            status = "succeeded"
        except asyncio.CancelledError:
            status = "canceled"
            msg = "canceled by estop"
        except Exception as exc:
            status = "failed"
            msg = str(exc)

        await self._send_json(
            ws,
            {
                "type": "arm_result",
                "task_id": task_id,
                "arm_id": arm_id,
                "status": status,
                "message": msg,
                "duration_s": round(time.monotonic() - t0, 3),
            },
        )
        await self._send_json(
            ws,
            {
                "type": "arm_state",
                "arm_id": arm_id,
                "state": "idle",
                "current_task_id": None,
            },
        )

    async def run_forever(self) -> None:
        while True:
            try:
                logger.info("Connecting to RDK Hub: %s", self._hub_url)
                async with websockets.connect(self._hub_url) as ws:
                    await self._send_json(
                        ws,
                        {"type": "arm_register", "arms": self._arms, "version": "1.0.0"},
                    )
                    async for raw_msg in ws:
                        if not isinstance(raw_msg, str):
                            continue
                        cmd = json.loads(raw_msg)
                        if cmd.get("type") != "arm_command":
                            continue

                        task_id = cmd.get("task_id", "")
                        arm_id = cmd.get("arm_id", "")
                        action = cmd.get("action", "")

                        if action == "estop":
                            existing = self._running_tasks.pop(arm_id, None)
                            if existing and not existing.done():
                                existing.cancel()
                            await self._handler.on_estop(arm_id)
                            await self._send_json(
                                ws,
                                {"type": "arm_state", "arm_id": arm_id, "state": "estopped"},
                            )
                            continue

                        if arm_id not in self._arms:
                            await self._send_json(
                                ws,
                                {
                                    "type": "arm_ack",
                                    "task_id": task_id,
                                    "arm_id": arm_id,
                                    "accepted": False,
                                    "message": "Unknown arm_id",
                                },
                            )
                            continue

                        prev = self._running_tasks.get(arm_id)
                        if prev and not prev.done():
                            await self._send_json(
                                ws,
                                {
                                    "type": "arm_ack",
                                    "task_id": task_id,
                                    "arm_id": arm_id,
                                    "accepted": False,
                                    "message": "Arm busy",
                                },
                            )
                            continue

                        await self._send_json(
                            ws,
                            {
                                "type": "arm_ack",
                                "task_id": task_id,
                                "arm_id": arm_id,
                                "accepted": True,
                                "message": "accepted",
                            },
                        )
                        self._running_tasks[arm_id] = asyncio.create_task(self._execute(ws, cmd))
            except Exception as exc:
                logger.warning("Hub connection lost (%s); reconnecting in 2s...", exc)
                await asyncio.sleep(2.0)


def cli() -> None:
    parser = argparse.ArgumentParser(description="Dual Robotic Arm WebSocket Worker")
    parser.add_argument("--hub", default="ws://192.168.1.117:8765/ws/arm")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    runner = ArmWsRunner(args.hub, DualArmHandler())
    try:
        asyncio.run(runner.run_forever())
    except KeyboardInterrupt:
        pass
