from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Literal

from ocean_board.config import AppConfig, CarRole
from ocean_board.protocol import CarPoseSnapshot, CarTelemetry, clamp_axis

logger = logging.getLogger(__name__)

PenaltyState = Literal["NORMAL", "PENALTY", "RECOVERY"]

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
    ws: Any = None
    mac: str = ""
    telemetry: CarTelemetry | None = None
    last_seen_ts: float = 0.0
    last_cmd_ts: float = 0.0
    last_motion: tuple[float, float] = (0.0, 0.0)
    locked: bool = True
    claimed_by: str = ""
    pose: CarPoseSnapshot = field(default_factory=CarPoseSnapshot)

    # 《蓝色循环》 competition state per car
    score: int = 0
    foam_count: int = 0
    fishing_net_count: int = 0
    bottle_cap_count: int = 0
    penalty_state: PenaltyState = "NORMAL"
    penalty_until_ts: float = 0.0
    danger_enter_ts: float | None = None
    safe_exit_ts: float | None = None
    speed_cap: float = 1.0

    @property
    def online(self) -> bool:
        return self.ws is not None and (time.monotonic() - self.last_seen_ts) < 5.0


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
                pose=CarPoseSnapshot(x=defn.spawn[0], y=defn.spawn[1], visible=False),
            )
            for car_id, defn in config.cars.items()
        }
        self._ws_to_car: dict[int, str] = {}

    def get_slot(self, car_id: str) -> CarSlot | None:
        return self._slots.get(car_id)

    def all_slots(self) -> dict[str, CarSlot]:
        return self._slots

    def reset_match_stats(self) -> None:
        for slot in self._slots.values():
            slot.score = 0
            slot.foam_count = 0
            slot.fishing_net_count = 0
            slot.bottle_cap_count = 0
            slot.penalty_state = "NORMAL"
            slot.penalty_until_ts = 0.0
            slot.danger_enter_ts = None
            slot.safe_exit_ts = None
            slot.speed_cap = 1.0
            slot.locked = True

    def set_role(self, car_id: str, role: CarRole) -> bool:
        slot = self._slots.get(car_id)
        if not slot:
            return False
        slot.role = role
        if role != "player":
            slot.claimed_by = ""
        return True

    def _resolve_car_id(self, tel: CarTelemetry) -> str | None:
        cid = tel.car_id.strip().upper()
        if cid in self._slots:
            return cid

        if cid:
            return None
        mac = tel.mac.strip().lower()
        if mac:
            for slot_id, slot in self._slots.items():
                if slot.configured_mac and slot.configured_mac == mac:
                    return slot_id
            for slot_id, slot in self._slots.items():
                if slot.mac and slot.mac == mac:
                    return slot_id

        for slot_id, slot in self._slots.items():
            if not slot.online and not slot.configured_mac:
                return slot_id
        return None

    async def on_car_telemetry(self, ws: Any, raw: dict[str, Any]) -> str | None:
        tel = CarTelemetry.model_validate(raw)
        ws_key = id(ws)
        car_id = self._ws_to_car.get(ws_key)

        if car_id is None:
            car_id = self._resolve_car_id(tel)
            if car_id is None:
                logger.warning("No free car slot for MAC=%s car_id=%s", tel.mac, tel.car_id)
                return None
            slot = self._slots[car_id]
            if slot.ws is not None and slot.ws is not ws:
                logger.info("Replacing stale connection on %s", car_id)
                self._ws_to_car.pop(id(slot.ws), None)
            slot.ws = ws
            self._ws_to_car[ws_key] = car_id
            logger.info("Car %s (%s) online from %s mac=%s", car_id, slot.role, tel.ip, tel.mac)

            if tel.car_id.strip().upper() != car_id:
                await self._send_json(ws, {"type": "set_car_id", "car_id": car_id})

        slot = self._slots[car_id]
        slot.mac = tel.mac.strip().lower()
        slot.telemetry = tel
        slot.last_seen_ts = time.monotonic()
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
        slot.locked = locked
        if locked:
            await self.send_stop(car_id)

    async def apply_penalty_state(self, car_id: str, state: PenaltyState) -> None:
        slot = self._slots.get(car_id)
        if not slot:
            return
        slot.penalty_state = state
        if state == "PENALTY":
            slot.locked = True
            slot.speed_cap = 0.0
            await self.send_stop(car_id)
            await self.send_command(car_id, {"type": "light", "mode": 9})  # 2Hz red flash
            await self.send_game_event(car_id, "penalty", message="Whirlpool Penalty 3s!")
        elif state == "RECOVERY":
            slot.locked = False
            slot.speed_cap = self._config.penalty.recovery_speed_cap
            await self.send_command(car_id, {"type": "speed", "coeff": 1.0})
            await self.send_command(car_id, {"type": "light", "mode": 10})  # 1Hz white flash
            await self.send_game_event(car_id, "recovery", message="Exit Danger (50% Speed)")
        else:
            slot.locked = False
            slot.speed_cap = 1.0
            await self.send_command(car_id, {"type": "speed", "coeff": 1.0})
            await self.send_command(car_id, {"type": "light", "mode": 2})  # Normal steady light
            await self.send_game_event(car_id, "playing", message=f"{car_id} Normal")

    async def send_move(self, car_id: str, x: float, y: float, source: str = "player") -> bool:
        slot = self._slots.get(car_id)
        if not slot or slot.ws is None:
            return False
        if source == "player" and slot.role != "player":
            return False
        if source != "player" and slot.role == "player":
            return False
        if slot.locked or slot.penalty_state == "PENALTY":
            await self.send_stop(car_id)
            return False

        scale = slot.speed_cap if slot.penalty_state == "RECOVERY" else 1.0
        cx, cy = clamp_axis(x * scale), clamp_axis(y * scale)
        slot.last_motion = (cx, cy)
        slot.last_cmd_ts = time.monotonic()
        return await self._send_json(slot.ws, {"type": "move", "x": cx, "y": cy})

    async def send_stop(self, car_id: str) -> bool:
        slot = self._slots.get(car_id)
        if not slot or slot.ws is None:
            return False
        slot.last_motion = (0.0, 0.0)
        slot.last_cmd_ts = time.monotonic()
        return await self._send_json(slot.ws, {"type": "move", "x": 0.0, "y": 0.0})

    async def send_estop_all(self) -> None:
        await asyncio.gather(*(self.send_stop(cid) for cid in self._slots), return_exceptions=True)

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

    def set_claimed_by(self, car_id: str, client_name: str) -> None:
        if car_id in self._slots:
            self._slots[car_id].claimed_by = client_name

    async def watchdog_tick(self) -> None:
        now = time.monotonic()
        timeout_s = self._config.game.player_cmd_timeout_s
        for car_id, slot in self._slots.items():
            if slot.ws is None:
                continue
            if slot.last_motion != (0.0, 0.0) and (now - slot.last_cmd_ts) > timeout_s:
                await self.send_stop(car_id)

    def snapshot(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for cid, slot in self._slots.items():
            tel = slot.telemetry
            result[cid] = {
                "role": slot.role,
                "marker_id": slot.marker_id,
                "online": slot.online,
                "mac": slot.mac,
                "ip": tel.ip if tel else "",
                "version": tel.version if tel else "",
                "free_sram": tel.free_sram if tel else 0,
                "battery_pct": tel.battery_pct if tel else -1,
                "charging": tel.charging if tel else False,
                "rssi": tel.rssi if tel else 0,
                "locked": slot.locked,
                "penalty_state": slot.penalty_state,
                "speed_cap": slot.speed_cap,
                "penalty_remaining_s": round(max(0, slot.penalty_until_ts - time.monotonic()), 1) if slot.penalty_state == "PENALTY" else 0.0,
                "score": slot.score,
                "foam_count": slot.foam_count,
                "fishing_net_count": slot.fishing_net_count,
                "bottle_cap_count": slot.bottle_cap_count,
                "claimed_by": slot.claimed_by,
                "pose": slot.pose.model_dump(),
            }
        return result

    @staticmethod
    async def _send_json(ws: Any, data: dict[str, Any]) -> bool:
        try:
            await ws.send(json.dumps(data, ensure_ascii=False))
            return True
        except Exception as exc:
            logger.debug("Send to car failed: %s", exc)
            return False
