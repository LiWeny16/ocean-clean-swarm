from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Literal

from ocean_board.config import AppConfig, CarRole, default_car_display_name
from ocean_board.protocol import CarPoseSnapshot, CarTelemetry, clamp_axis

logger = logging.getLogger(__name__)

PenaltyState = Literal["NORMAL", "PENALTY", "IMMUNE", "ELIMINATED"]

# Game state -> SparkBot LCD emotion & status presets
GAME_EMOTION_PRESETS: dict[str, tuple[str, str, str]] = {
    "idle": ("neutral", "STANDBY", ""),
    "selected": ("loving", "SELECTED", "popup"),
    "playing": ("cool", "PLAYING", ""),
    "ai_cruising": ("thinking", "AI BOT", ""),
    "scored": ("laughing", "SCORED!", "success"),
    "penalty": ("shocked", "PENALTY 3s", "vibration"),
    "recovery": ("embarrassed", "RECOVERY 50%", ""),
    "arm_busy": ("surprised", "ARM BUSY", ""),
    "paused": ("sleepy", "PAUSED", ""),
    "estop": ("shocked", "E-STOP!", "vibration"),
    "victory": ("happy", "VICTORY!", "success"),
}


@dataclass
class CarSlot:
    car_id: str
    role: CarRole
    marker_id: int
    configured_mac: str = ""
    display_name: str = ""
    telemetry_timeout_s: float = 5.0
    ws: Any = None
    mac: str = ""
    telemetry: CarTelemetry | None = None
    last_seen_ts: float = 0.0
    last_cmd_ts: float = 0.0
    last_motion: tuple[float, float] = (0.0, 0.0)
    needs_neutral: bool = False
    motion_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)
    locked: bool = True
    claimed_by: str = ""
    boarded_order: int = 0
    open_play: bool = False
    control_epoch: int = 0
    pose: CarPoseSnapshot = field(default_factory=CarPoseSnapshot)

    # 《蓝色循环》 competition state per car
    score: int = 0
    foam_count: int = 0
    fishing_net_count: int = 0
    bottle_cap_count: int = 0
    recycle_awards: list[dict[str, Any]] = field(default_factory=list)
    penalty_state: PenaltyState = "NORMAL"
    penalty_count: int = 0
    penalty_until_ts: float = 0.0
    danger_enter_ts: float | None = None
    speed_cap: float = 1.0

    @property
    def allows_player(self) -> bool:
        return self.open_play or self.role == "player"

    @property
    def control_role(self) -> CarRole:
        if self.open_play:
            if self.claimed_by:
                return "player"
            if self.role == "player":
                return "ai_safe"
        return self.role

    @property
    def online(self) -> bool:
        return self.ws is not None and (time.monotonic() - self.last_seen_ts) < self.telemetry_timeout_s


class FleetManager:
    """Manages the four uniform-firmware ESP32 SparkBots (A1..A4)."""

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._slots: dict[str, CarSlot] = {
            car_id: CarSlot(
                car_id=car_id,
                role=defn.role,
                marker_id=defn.marker_id,
                configured_mac=defn.mac.strip().lower(),
                display_name=defn.display_name.strip() or default_car_display_name(car_id),
                telemetry_timeout_s=config.network.car_telemetry_timeout_s,
                open_play=config.game.default_mode == "open",
                pose=CarPoseSnapshot(x=defn.spawn[0], y=defn.spawn[1], visible=False),
            )
            for car_id, defn in config.cars.items()
        }
        self._ws_to_car: dict[int, str] = {}
        self._penalty_paused_at: float | None = None
        self._next_boarded_order = 1
        self._demo_mode = bool(config.game.continuous_demo)
        self._pregame_drive_enabled = self._demo_mode
        if self._demo_mode:
            for slot in self._slots.values():
                slot.locked = False

    def get_slot(self, car_id: str) -> CarSlot | None:
        return self._slots.get(car_id)

    def all_slots(self) -> dict[str, CarSlot]:
        return self._slots

    def reset_match_stats(self) -> None:
        self._penalty_paused_at = None
        for slot in self._slots.values():
            slot.score = 0
            slot.foam_count = 0
            slot.fishing_net_count = 0
            slot.bottle_cap_count = 0
            slot.recycle_awards.clear()
            slot.penalty_state = "NORMAL"
            slot.penalty_count = 0
            slot.penalty_until_ts = 0.0
            slot.danger_enter_ts = None
            slot.speed_cap = 1.0
            slot.locked = not self._demo_mode

    def set_role(self, car_id: str, role: CarRole) -> bool:
        slot = self._slots.get(car_id)
        if not slot:
            return False
        if slot.role != role:
            slot.role = role
            slot.control_epoch += 1
        if not slot.allows_player:
            self.set_claimed_by(car_id, "")
        return True

    def set_open_play(self, enabled: bool) -> None:
        for slot in self._slots.values():
            if slot.open_play != enabled:
                slot.open_play = enabled
                slot.control_epoch += 1

    def _resolve_car_id(self, cid: str, mac: str) -> str | None:
        matched = None
        if mac:
            matched = next(
                (slot.car_id for slot in self._slots.values() if slot.configured_mac == mac),
                None,
            )
            if matched is None:
                matched = next(
                    (slot.car_id for slot in self._slots.values() if not slot.configured_mac and slot.mac == mac),
                    None,
                )

        if cid:
            slot = self._slots.get(cid)
            if slot is None or (matched is not None and matched != cid):
                return None
            if slot.configured_mac and slot.configured_mac != mac:
                return None
            if slot.online and slot.mac and slot.mac != mac:
                return None
            return cid

        if matched is not None:
            return matched
        return next(
            (slot.car_id for slot in self._slots.values() if not slot.online and not slot.configured_mac),
            None,
        )

    async def on_car_telemetry(self, ws: Any, raw: dict[str, Any]) -> str | None:
        tel = CarTelemetry.model_validate(raw)
        reported_id = tel.car_id.strip().upper()
        mac = tel.mac.strip().lower()
        ws_key = id(ws)
        car_id = self._ws_to_car.get(ws_key)
        if car_id is not None:
            slot = self._slots[car_id]
            if (
                slot.ws is not ws
                or (reported_id and reported_id != car_id)
                or (slot.configured_mac and slot.configured_mac != mac)
                or (slot.mac and mac and slot.mac != mac)
            ):
                return None
            slot.mac = mac or slot.mac
            slot.telemetry = tel
            slot.last_seen_ts = time.monotonic()
            return car_id

        car_id = self._resolve_car_id(reported_id, mac)
        if car_id is None:
            logger.warning("No matching car slot for MAC=%s car_id=%s", tel.mac, tel.car_id)
            return None

        slot = self._slots[car_id]
        async with slot.motion_lock:
            if self._resolve_car_id(reported_id, mac) != car_id:
                return None
            reconnecting = slot.telemetry is not None
            # Keep the old socket's mapping until it disconnects so late telemetry
            # is ignored instead of registering that socket again.
            slot.ws = ws
            self._ws_to_car[ws_key] = car_id
            slot.mac = mac
            slot.telemetry = tel
            slot.last_seen_ts = time.monotonic()
            slot.last_cmd_ts = 0.0
            slot.last_motion = (0.0, 0.0)
            slot.needs_neutral = reconnecting
            logger.info("Car %s (%s) online from %s mac=%s", car_id, slot.role, tel.ip, tel.mac)

            if reported_id != car_id:
                await self._send_json(ws, {"type": "set_car_id", "car_id": car_id})
            if reconnecting:
                await self._send_motion(slot, 0.0, 0.0)
        return car_id

    def on_car_disconnected(self, ws: Any) -> None:
        car_id = self._ws_to_car.pop(id(ws), None)
        if car_id and car_id in self._slots:
            slot = self._slots[car_id]
            if slot.ws is ws:
                slot.ws = None
                slot.last_motion = (0.0, 0.0)
                logger.warning("Car %s disconnected", car_id)

    def update_pose(self, car_id: str, pose: CarPoseSnapshot) -> None:
        if car_id in self._slots:
            self._slots[car_id].pose = pose

    async def set_locked(self, car_id: str, locked: bool) -> None:
        slot = self._slots.get(car_id)
        if not slot:
            return
        slot.locked = locked or slot.penalty_state in ("PENALTY", "ELIMINATED")
        if slot.locked:
            await self.send_stop(car_id)

    async def apply_penalty_state(self, car_id: str, state: PenaltyState) -> None:
        slot = self._slots.get(car_id)
        if not slot:
            return
        slot.penalty_state = state
        if state in ("PENALTY", "ELIMINATED"):
            slot.locked = True
            slot.speed_cap = 0.0
            await self.send_stop(car_id)
            await self.send_command(car_id, {"type": "light", "mode": 9})  # 2Hz red flash
            message = f"Strike {slot.penalty_count}/3: STOP" if slot.penalty_count else "Practice stop"
            if state == "ELIMINATED":
                message = "OUT: third strike"
            await self.send_game_event(car_id, "penalty", message=message)
        elif state == "IMMUNE":
            slot.locked = (not self._demo_mode) and self._pregame_drive_enabled and not slot.claimed_by
            slot.speed_cap = 1.0
            await self.send_command(car_id, {"type": "speed", "coeff": 1.0})
            await self.send_command(car_id, {"type": "light", "mode": 10})  # 1Hz white flash
            await self.send_emotion(car_id, "embarrassed", status="IMMUNE", message="3s shield: leave danger")
        else:
            slot.locked = (not self._demo_mode) and self._pregame_drive_enabled and not slot.claimed_by
            slot.speed_cap = 1.0
            await self.send_command(car_id, {"type": "speed", "coeff": 1.0})
            await self.send_command(car_id, {"type": "light", "mode": 2})  # Normal steady light
            await self.send_game_event(car_id, "playing", message=f"{car_id} Normal")

    async def send_move(self, car_id: str, x: float, y: float, source: str = "player") -> bool:
        slot = self._slots.get(car_id)
        if slot is None:
            return False
        async with slot.motion_lock:
            if not slot.online or ((source == "player") != (slot.control_role == "player")):
                return False
            if slot.needs_neutral or slot.locked or slot.penalty_state in ("PENALTY", "ELIMINATED"):
                await self._send_motion(slot, 0.0, 0.0)
                return False

            scale = slot.speed_cap if slot.penalty_state == "RECOVERY" else 1.0
            out_x = clamp_axis(x * scale)
            out_y = clamp_axis(y * scale)
            if (
                (out_x != 0.0 or out_y != 0.0)
                and slot.last_motion == (out_x, out_y)
                and (time.monotonic() - slot.last_cmd_ts) < 0.040
            ):
                return True
            return await self._send_motion(slot, out_x, out_y)

    async def _send_motion(self, slot: CarSlot, x: float, y: float) -> bool:
        ws = slot.ws
        if ws is None or not await self._send_json(ws, {"type": "move", "x": x, "y": y}):
            return False
        if slot.ws is ws:
            slot.last_motion = (x, y)
            slot.last_cmd_ts = time.monotonic()
            if x == y == 0:
                slot.needs_neutral = False
        return True

    async def send_stop(self, car_id: str) -> bool:
        slot = self._slots.get(car_id)
        if slot is None:
            return False
        async with slot.motion_lock:
            return await self._send_motion(slot, 0.0, 0.0)

    async def send_estop_all(self) -> None:
        self._pregame_drive_enabled = False
        for slot in self._slots.values():
            slot.locked = True
        await asyncio.gather(*(self.send_stop(cid) for cid in self._slots))

    async def send_command(self, car_id: str, payload: dict[str, Any]) -> bool:
        slot = self._slots.get(car_id)
        if not slot or slot.ws is None:
            return False
        return await self._send_json(slot.ws, payload)

    async def send_shake(
        self,
        car_id: str,
        emotion: str = "loving",
        status: str = "",
        message: str = "",
        sound: str = "popup",
    ) -> bool:
        payload: dict[str, Any] = {
            "type": "shake",
            "emotion": emotion,
            "status": status or f"{car_id} · SELECTED",
            "sound": sound,
        }
        if message:
            payload["message"] = message
        return await self.send_command(car_id, payload)

    async def send_emotion(
        self,
        car_id: str,
        emotion: str,
        status: str = "",
        message: str = "",
        notify: str = "",
        sound: str = "",
    ) -> bool:
        payload: dict[str, Any] = {"type": "emotion", "emotion": emotion}
        if status:
            payload["status"] = status
        if message:
            payload["message"] = message
        if notify:
            payload["notify"] = notify
        if sound:
            payload["sound"] = sound
        return await self.send_command(car_id, payload)

    async def send_game_event(self, car_id: str, event: str, message: str = "") -> bool:
        preset = GAME_EMOTION_PRESETS.get(event)
        if not preset:
            return False
        emotion, status_tag, sound = preset
        status = f"{car_id} · {status_tag}"
        return await self.send_emotion(
            car_id,
            emotion=emotion,
            status=status,
            message=message,
            sound=sound,
        )

    def enable_pregame_drive(self) -> None:
        self._pregame_drive_enabled = True
        for car_id, slot in self._slots.items():
            self.set_claimed_by(car_id, slot.claimed_by)

    @property
    def practice_enabled(self) -> bool:
        return self._pregame_drive_enabled

    def lobby(self) -> dict[str, Any]:
        boarded = [s for s in self._slots.values() if s.claimed_by and s.allows_player]
        first = min(boarded, key=lambda s: s.boarded_order, default=None)
        return {"boarded": len(boarded), "capacity": len(self._slots),
                "host_car": first.car_id if first else None}

    def set_claimed_by(self, car_id: str, client_name: str, *, boarded_order: int = 0) -> None:
        slot = self._slots.get(car_id)
        if slot is None:
            return
        if slot.claimed_by != client_name:
            slot.claimed_by = client_name
            slot.boarded_order = (boarded_order or self._next_boarded_order) if client_name else 0
            if client_name and not boarded_order:
                self._next_boarded_order += 1
            slot.control_epoch += 1
            slot.needs_neutral |= slot.last_motion != (0.0, 0.0)
        if self._demo_mode and self._pregame_drive_enabled:
            slot.locked = slot.penalty_state in ("PENALTY", "ELIMINATED")
        elif self._pregame_drive_enabled:
            slot.locked = not (client_name and slot.allows_player and slot.penalty_state not in ("PENALTY", "ELIMINATED"))

    async def watchdog_tick(self) -> None:
        timeout_s = self._config.game.player_cmd_timeout_s

        async def stop_stale_motion(slot: CarSlot) -> None:
            async with slot.motion_lock:
                if slot.last_motion != (0.0, 0.0) and (
                    not slot.online or time.monotonic() - slot.last_cmd_ts > timeout_s
                ):
                    await self._send_motion(slot, 0.0, 0.0)

        moving = [slot for slot in self._slots.values() if slot.last_motion != (0.0, 0.0)]
        await asyncio.gather(*(stop_stale_motion(slot) for slot in moving))

    def pause_penalty_clock(self) -> None:
        if self._penalty_paused_at is None:
            self._penalty_paused_at = time.monotonic()

    def resume_penalty_clock(self) -> None:
        if self._penalty_paused_at is None:
            return
        pause_s = time.monotonic() - self._penalty_paused_at
        for slot in self._slots.values():
            if slot.penalty_until_ts:
                slot.penalty_until_ts += pause_s
            slot.danger_enter_ts = None
        self._penalty_paused_at = None

    def snapshot(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for cid, slot in self._slots.items():
            tel = slot.telemetry
            control_mode = "human" if slot.claimed_by else "waiting"
            if slot.control_role != "player":
                control_mode = "ai"
            result[cid] = {
                "display_name": slot.display_name or default_car_display_name(cid),
                "control_mode": control_mode,
                "joinable": slot.online and slot.allows_player and not slot.claimed_by,
                "role": slot.role,
                "marker_id": slot.marker_id,
                "online": slot.online,
                "mac": slot.mac,
                "ip": tel.ip if tel else "",
                "version": tel.version if tel else "",
                "board": tel.board if tel else "",
                "ssid": tel.ssid if tel else "",
                "chassis_online": tel.chassis_online if tel else False,
                "light_mode": tel.light_mode if tel else 2,
                "motor_cfg": tel.motor_cfg if tel else 2,
                "uptime_s": tel.uptime_s if tel else 0,
                "free_sram": tel.free_sram if tel else 0,
                "battery_pct": tel.battery_pct if tel else -1,
                "charging": tel.charging if tel else False,
                "rssi": tel.rssi if tel else 0,
                "locked": slot.locked,
                "penalty_state": slot.penalty_state,
                "penalty_count": slot.penalty_count,
                "speed_cap": slot.speed_cap,
                "penalty_remaining_s": round(max(0, slot.penalty_until_ts - (self._penalty_paused_at or time.monotonic())), 1)
                if slot.penalty_state in ("PENALTY", "IMMUNE") else 0.0,
                "score": slot.score,
                "foam_count": slot.foam_count,
                "fishing_net_count": slot.fishing_net_count,
                "bottle_cap_count": slot.bottle_cap_count,
                "recycle_awards": list(slot.recycle_awards),
                "claimed_by": slot.claimed_by,
                "pose": slot.pose.model_dump(),
            }
        return result

    async def _send_json(self, ws: Any, data: dict[str, Any]) -> bool:
        try:
            await asyncio.wait_for(
                ws.send(json.dumps(data, ensure_ascii=False)),
                timeout=self._config.network.car_send_timeout_s,
            )
            return True
        except Exception as exc:
            logger.debug("Send to car failed: %s", exc)
            return False
