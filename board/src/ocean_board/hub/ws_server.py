from __future__ import annotations

import asyncio
import json
import os
import hmac
import time
import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import websockets
from websockets.asyncio.server import ServerConnection
from websockets.exceptions import ConnectionClosed

from ocean_board.config import AppConfig
from ocean_board.hub.arm_bridge import ArmBridge
from ocean_board.hub.dog_bridge import DogBridge
from ocean_board.hub.fleet_manager import FleetManager

logger = logging.getLogger(__name__)


class UdpDiscoveryProtocol(asyncio.DatagramProtocol):
    """Replies to SPARKBOT_DISCOVER UDP probes with ws_port."""

    def __init__(self, ws_port: int) -> None:
        self._ws_port = ws_port
        self._transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self._transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        text = data.decode("utf-8", errors="ignore").strip()
        if text == "SPARKBOT_DISCOVER" and self._transport is not None:
            reply = json.dumps({"type": "discover_ack", "ws_port": self._ws_port}).encode("utf-8")
            self._transport.sendto(reply, addr)


@dataclass
class AppClientSession:
    ws: ServerConnection
    bound_car_id: str | None = None
    client_name: str = ""
    is_admin: bool = False
    auth_retry_after: float = 0.0


class HubWsServer:
    """Unified WebSocket Hub on RDK S100 (:8765) for Cars, Android Apps, and Robotic Arms."""

    def __init__(
        self,
        config: AppConfig,
        fleet: FleetManager,
        arm_bridge: ArmBridge,
        dog_bridge: DogBridge | None = None,
        state_provider: Callable[[str | None], dict[str, Any]] | None = None,
        match_command_handler: Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None]] | None = None,
    ) -> None:
        self._config = config
        self._fleet = fleet
        self._arm_bridge = arm_bridge
        self._dog_bridge = dog_bridge or DogBridge(config)
        self._state_provider = state_provider
        self._match_command_handler = match_command_handler
        self._app_sessions: dict[int, AppClientSession] = {}
        self._app_bind_lock = asyncio.Lock()
        self._recent_welcomes: dict[str, float] = {}
        self._command_tasks: set[asyncio.Task] = set()
        self._ws_server: Any = None
        self._udp_transport: asyncio.DatagramTransport | None = None

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        self._udp_transport, _ = await loop.create_datagram_endpoint(
            lambda: UdpDiscoveryProtocol(self._config.network.ws_port),
            local_addr=("0.0.0.0", self._config.network.udp_discover_port),
            allow_broadcast=True,
        )
        self._ws_server = await websockets.serve(
            self._handle_connection,
            self._config.network.ws_host,
            self._config.network.ws_port,
            ping_interval=5,
            ping_timeout=10,
        )
        logger.info(
            "Hub listening on ws://%s:%d (UDP discover :%d)",
            self._config.network.ws_host,
            self._config.network.ws_port,
            self._config.network.udp_discover_port,
        )

    async def stop(self) -> None:
        for task in self._command_tasks:
            task.cancel()
        await asyncio.gather(*self._command_tasks, return_exceptions=True)
        if self._udp_transport is not None:
            self._udp_transport.close()
            self._udp_transport = None
        if self._ws_server is not None:
            self._ws_server.close()
            await self._ws_server.wait_closed()
            self._ws_server = None

    async def broadcast_app_state(self) -> None:
        if not self._app_sessions or not self._state_provider:
            return
        stale: list[int] = []
        for key, session in list(self._app_sessions.items()):
            payload = self._state_provider(self._active_binding(session))
            try:
                await session.ws.send(json.dumps(payload, ensure_ascii=False))
            except Exception:
                stale.append(key)
        for key in stale:
            session = self._app_sessions.get(key)
            if session:
                await self._release_player_car(session)

    async def _handle_connection(self, ws: ServerConnection) -> None:
        path = ws.request.path if ws.request else "/ws"
        if path in ("/", "/ws", "/ws/car"):
            await self._serve_car(ws)
        elif path == "/ws/app":
            await self._serve_app(ws)
        elif path == "/ws/arm":
            await self._serve_arm(ws)
        elif path == "/ws/dog":
            await self._serve_dog(ws)
        else:
            logger.warning("Unknown WebSocket path %s; closing", path)
            await ws.close(code=1008, reason=f"Unknown path {path}")

    async def _serve_car(self, ws: ServerConnection) -> None:
        try:
            async for message in ws:
                if not isinstance(message, str):
                    continue
                try:
                    raw = json.loads(message)
                except json.JSONDecodeError:
                    continue
                msg_type = raw.get("type")
                if msg_type == "telemetry":
                    await self._fleet.on_car_telemetry(ws, raw)
                elif msg_type == "ping":
                    await ws.send(json.dumps({"type": "pong", "ts": raw.get("ts", 0)}))
                elif msg_type == "config_ack":
                    logger.info("Car config_ack: %s", raw)
        except ConnectionClosed:
            pass
        finally:
            self._fleet.on_car_disconnected(ws)

    async def _serve_app(self, ws: ServerConnection) -> None:
        session = AppClientSession(ws=ws)
        ws_key = id(ws)
        self._app_sessions[ws_key] = session
        logger.info("Android App connected from %s", ws.remote_address)
        try:
            async for message in ws:
                if not isinstance(message, str):
                    continue
                try:
                    raw = json.loads(message)
                except json.JSONDecodeError:
                    continue
                if raw.get("type") in ("match_start", "player_start", "arm_spawn"):
                    # Do not block this socket's pause/estop while waiting for hardware replies.
                    task = asyncio.create_task(self._handle_app_message(session, raw))
                    self._command_tasks.add(task)
                    task.add_done_callback(self._command_tasks.discard)
                else:
                    await self._handle_app_message(session, raw)
        except ConnectionClosed:
            pass
        finally:
            await self._release_player_car(session)
            self._app_sessions.pop(ws_key, None)
            logger.info("Android App disconnected (%s)", session.bound_car_id)

    def _active_binding(self, session: AppClientSession) -> str | None:
        slot = self._fleet.get_slot(session.bound_car_id or "")
        if (
            slot is None
            or not slot.allows_player
            or not slot.claimed_by
            or slot.claimed_by != session.client_name
        ):
            return None
        return session.bound_car_id

    async def _release_player_car(self, session: AppClientSession) -> None:
        async with self._app_bind_lock:
            car_id = self._active_binding(session)
            session.bound_car_id = None
            if car_id:
                await self._fleet.send_stop(car_id)
                self._fleet.set_claimed_by(car_id, "")

    async def _claim_player_car(self, session: AppClientSession, car_id: str, client_name: str) -> bool:
        async with self._app_bind_lock:
            slot = self._fleet.get_slot(car_id)
            previous = self._active_binding(session)
            if slot is None or not slot.allows_player or (slot.claimed_by and previous != car_id):
                return False
            if previous == car_id:
                return True
            boarded_order = self._fleet.get_slot(previous).boarded_order if previous else 0
            if previous:
                await self._fleet.send_stop(previous)
                if not slot.allows_player:
                    return False
                self._fleet.set_claimed_by(previous, "")
            session.bound_car_id = car_id
            session.client_name = client_name
            self._fleet.set_claimed_by(car_id, client_name, boarded_order=boarded_order)
            await self._fleet.send_stop(car_id)
            return self._active_binding(session) == car_id

    def _welcome_player(self, client_name: str) -> None:
        now = time.monotonic()
        self._recent_welcomes = {
            name: at for name, at in self._recent_welcomes.items() if now - at < 10
        }
        if client_name in self._recent_welcomes:
            return
        self._recent_welcomes[client_name] = now
        task = asyncio.create_task(self._dog_bridge.react("cheer", text="有新的伙伴加入啦！"))
        self._command_tasks.add(task)
        task.add_done_callback(self._command_tasks.discard)

    async def _handle_app_message(self, session: AppClientSession, raw: dict[str, Any]) -> None:
        msg_type = raw.get("type")
        if msg_type == "admin_login":
            expected = os.environ.get(self._config.network.admin_pin_env, "")
            allowed = time.monotonic() >= session.auth_retry_after
            session.is_admin = bool(expected) and allowed and hmac.compare_digest(
                expected.encode(), str(raw.get("pin", "")).encode())
            if not session.is_admin:
                session.auth_retry_after = time.monotonic() + 2
            await session.ws.send(json.dumps({"type": "admin_ack", "ok": session.is_admin}))
            return
        privileged = {"match_start", "match_pause", "match_resume", "match_reset", "match_finish",
                      "estop_all", "set_car_role", "set_game_params", "arm_spawn", "dog_react", "dog_resume",
                      "shake", "speed", "light", "dance", "motor_config", "emotion", "game_event"}
        if msg_type in privileged and not session.is_admin:
            await session.ws.send(json.dumps({"type": "error", "code": "admin_required"}))
            return
        if msg_type == "bind_car":
            car_id = str(raw.get("car_id", "")).strip().upper()
            client_name = str(raw.get("client_name", "")) or f"app-{id(session.ws)}"
            joining = self._active_binding(session) is None
            if not await self._claim_player_car(session, car_id, client_name):
                await session.ws.send(
                    json.dumps(
                        {
                            "type": "bind_ack",
                            "ok": False,
                            "car_id": car_id,
                            "message": f"{car_id} is unavailable",
                        }
                    )
                )
                return
            feedback_sent = await self._fleet.send_game_event(
                car_id,
                "selected",
                message=f"Player bound {car_id}",
            )
            await session.ws.send(
                json.dumps(
                    {
                        "type": "bind_ack",
                        "ok": True,
                        "car_id": car_id,
                        "message": f"bound to {car_id}" + (" (display ack)" if feedback_sent else " (offline)"),
                    }
                )
            )
            if joining:
                self._welcome_player(session.client_name)
                if (self._match_command_handler and self._state_provider
                        and self._state_provider(None).get("match_state") == "finished"):
                    await self._match_command_handler({"type": "captain_boarded"})
            return

        if msg_type == "player_start":
            car_id = self._active_binding(session)
            reason = "只有首位登船的船长可以开赛"
            if car_id and self._fleet.lobby()["host_car"] == car_id:
                slot = self._fleet.get_slot(car_id)
                if slot.online and self._match_command_handler is not None:
                    reply = await self._match_command_handler({"type": "player_start"})
                    if reply:
                        await session.ws.send(json.dumps(reply, ensure_ascii=False))
                    await self.broadcast_app_state()
                    return
                reason = "请等待本车与主控连接"
            await session.ws.send(json.dumps({"type":"match_ack", "cmd":"player_start",
                                               "ok":False, "message":reason}, ensure_ascii=False))
            return

        if msg_type == "unbind_car":
            await self._release_player_car(session)
            return

        if msg_type == "ping":
            await session.ws.send(json.dumps({"type": "pong", "ts": raw.get("ts", 0)}))
            return

        if msg_type == "dog_react":
            await self._dog_bridge.react(
                event=str(raw.get("event", "cheer")),
                text=str(raw.get("text", "")),
                volume=raw.get("volume"),
            )
            return

        if msg_type == "dog_resume":
            ok = await self._dog_bridge.resume()
            await session.ws.send(json.dumps({
                "type": "match_ack", "cmd": msg_type, "ok": ok,
                "message": "" if ok else "未收到机器狗的恢复确认",
            }, ensure_ascii=False))
            return

        if msg_type in ("match_start", "match_pause", "match_resume", "match_reset", "match_finish", "set_car_role", "set_game_params", "estop_all", "arm_spawn"):
            if msg_type == "estop_all":
                await self._dog_bridge.stop()
            if self._match_command_handler is not None:
                reply = await self._match_command_handler(raw)
                if reply is not None:
                    await session.ws.send(json.dumps(reply))
                await self.broadcast_app_state()
            return

        bound_car = self._active_binding(session)
        target_car = str(raw.get("car_id") or bound_car or "").strip().upper()
        if msg_type == "estop" and not target_car:
            await self._dog_bridge.stop()
            return
        if not target_car:
            return
        if not session.is_admin and target_car != bound_car:
            await session.ws.send(json.dumps({"type": "error", "code": "car_not_bound"}))
            return

        if msg_type == "move":
            if self._state_provider and self._state_provider(None).get("match_state") not in ("idle", "running"):
                await self._fleet.send_stop(target_car)
                return
            await self._fleet.send_move(
                target_car,
                float(raw.get("x", 0.0)),
                float(raw.get("y", 0.0)),
                source="player",
            )
        elif msg_type == "estop":
            await asyncio.gather(self._fleet.send_stop(target_car), self._dog_bridge.stop())
            await self._fleet.send_game_event(target_car, "estop", message="Emergency Stop!")
        elif msg_type == "shake":
            slot = self._fleet.get_slot(target_car)
            if slot is None or slot.locked or slot.penalty_state != "NORMAL":
                return
            await self._fleet.send_shake(
                target_car,
                emotion=str(raw.get("emotion", "loving")),
                status=str(raw.get("status", f"{target_car} · SHAKE")),
                message=str(raw.get("message", "")),
                sound=str(raw.get("sound", "popup")),
            )
        elif msg_type == "emotion":
            await self._fleet.send_emotion(
                target_car,
                emotion=str(raw.get("emotion", "happy")),
                status=str(raw.get("status", "")),
                message=str(raw.get("message", "")),
                notify=str(raw.get("notify", "")),
                sound=str(raw.get("sound", "")),
            )
        elif msg_type == "game_event":
            await self._fleet.send_game_event(
                target_car,
                event=str(raw.get("event", "playing")),
                message=str(raw.get("message", "")),
            )
        elif msg_type in ("speed", "light", "dance", "motor_config"):
            slot = self._fleet.get_slot(target_car)
            if slot and slot.penalty_state == "NORMAL" and not slot.locked:
                forward = dict(raw)
                forward.pop("car_id", None)
                await self._fleet.send_command(target_car, forward)

    async def _serve_arm(self, ws: ServerConnection) -> None:
        logger.info("Robotic Arm client connected from %s", ws.remote_address)
        try:
            async for message in ws:
                if not isinstance(message, str):
                    continue
                try:
                    raw = json.loads(message)
                except json.JSONDecodeError:
                    continue
                await self._arm_bridge.handle_arm_message(ws, raw)
        except ConnectionClosed:
            pass
        finally:
            self._arm_bridge.on_arm_disconnected(ws)

    async def _serve_dog(self, ws: ServerConnection) -> None:
        logger.info("Robot Dog connected from %s", ws.remote_address)
        try:
            async for message in ws:
                if not isinstance(message, str):
                    continue
                try:
                    raw = json.loads(message)
                except json.JSONDecodeError:
                    continue
                await self._dog_bridge.handle_message(ws, raw)
        except ConnectionClosed:
            pass
        finally:
            self._dog_bridge.on_disconnected(ws)
