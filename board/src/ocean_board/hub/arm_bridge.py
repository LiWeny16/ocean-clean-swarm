from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from ocean_board.config import AppConfig
from ocean_board.protocol import ArmAckMsg, ArmCommandMsg, ArmRegister, ArmResultMsg, ArmStateMsg

logger = logging.getLogger(__name__)


@dataclass
class ArmSession:
    arm_id: str
    ws: Any = None
    state: str = "idle"
    version: str = ""
    current_task_id: str | None = None
    error: str | None = None


class ArmBridge:
    """WebSocket bridge for dual robotic arms (PiPER-X and Qingyu A03)."""

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._arms: dict[str, ArmSession] = {
            arm_id: ArmSession(arm_id=arm_id) for arm_id in config.arms.endpoints
        }
        self._ws_to_arms: dict[int, list[str]] = {}
        self._pending_tasks: dict[str, asyncio.Future[ArmResultMsg]] = {}

    async def handle_arm_message(self, ws: Any, raw: dict[str, Any]) -> None:
        msg_type = raw.get("type")
        if msg_type == "arm_register":
            reg = ArmRegister.model_validate(raw)
            ws_key = id(ws)
            registered = self._ws_to_arms.setdefault(ws_key, [])
            for arm_id in reg.arms:
                session = self._arms.setdefault(arm_id, ArmSession(arm_id=arm_id))
                session.ws = ws
                session.state = "idle"
                session.version = reg.version
                if arm_id not in registered:
                    registered.append(arm_id)
            logger.info("Registered robotic arms: %s (version=%s)", reg.arms, reg.version)
            await ws.send(json.dumps({"type": "arm_register_ack", "ok": True, "arms": reg.arms}))

        elif msg_type == "arm_state":
            st = ArmStateMsg.model_validate(raw)
            session = self._arms.setdefault(st.arm_id, ArmSession(arm_id=st.arm_id))
            session.ws = ws
            session.state = st.state
            session.current_task_id = st.current_task_id
            session.error = st.error

        elif msg_type == "arm_ack":
            ack = ArmAckMsg.model_validate(raw)
            logger.debug("Arm ack task=%s arm=%s accepted=%s", ack.task_id, ack.arm_id, ack.accepted)
            if not ack.accepted and ack.task_id in self._pending_tasks:
                fut = self._pending_tasks.pop(ack.task_id)
                if not fut.done():
                    fut.set_result(
                        ArmResultMsg(
                            task_id=ack.task_id,
                            arm_id=ack.arm_id,
                            status="failed",
                            message=f"Rejected: {ack.message}",
                        )
                    )

        elif msg_type == "arm_result":
            res = ArmResultMsg.model_validate(raw)
            session = self._arms.get(res.arm_id)
            if session:
                session.state = "idle"
                session.current_task_id = None
            fut = self._pending_tasks.pop(res.task_id, None)
            if fut and not fut.done():
                fut.set_result(res)

    def on_arm_disconnected(self, ws: Any) -> None:
        arm_ids = self._ws_to_arms.pop(id(ws), [])
        for arm_id in arm_ids:
            session = self._arms.get(arm_id)
            if session and session.ws is ws:
                session.ws = None
                session.state = "offline"
                logger.warning("Arm %s disconnected", arm_id)

    async def dispatch_task(
        self,
        arm_id: str,
        action: str,
        params: dict[str, Any] | None = None,
        timeout_s: float = 15.0,
    ) -> ArmResultMsg:
        session = self._arms.get(arm_id)
        if not session or session.ws is None:
            return ArmResultMsg(
                task_id="",
                arm_id=arm_id,
                status="failed",
                message=f"Arm '{arm_id}' is offline",
            )

        task_id = f"task-{uuid.uuid4().hex[:8]}"
        cmd = ArmCommandMsg(
            task_id=task_id,
            arm_id=arm_id,
            action=action,
            params=params or {},
            timeout_s=timeout_s,
        )
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[ArmResultMsg] = loop.create_future()
        self._pending_tasks[task_id] = fut

        try:
            await session.ws.send(cmd.model_dump_json())
            return await asyncio.wait_for(fut, timeout=timeout_s)
        except asyncio.TimeoutError:
            self._pending_tasks.pop(task_id, None)
            return ArmResultMsg(
                task_id=task_id,
                arm_id=arm_id,
                status="failed",
                message=f"Timed out after {timeout_s}s",
            )
        except Exception as exc:
            self._pending_tasks.pop(task_id, None)
            return ArmResultMsg(
                task_id=task_id,
                arm_id=arm_id,
                status="failed",
                message=str(exc),
            )

    async def estop_all(self) -> None:
        for arm_id, session in self._arms.items():
            if session.ws is not None:
                cmd = ArmCommandMsg(
                    task_id=f"estop-{uuid.uuid4().hex[:6]}",
                    arm_id=arm_id,
                    action="estop",
                    timeout_s=2.0,
                )
                try:
                    await session.ws.send(cmd.model_dump_json())
                except Exception:
                    pass

    def snapshot(self) -> dict[str, Any]:
        return {
            arm_id: {
                "online": session.ws is not None,
                "state": session.state if session.ws is not None else "offline",
                "version": session.version,
                "current_task_id": session.current_task_id,
                "error": session.error,
            }
            for arm_id, session in self._arms.items()
        }
