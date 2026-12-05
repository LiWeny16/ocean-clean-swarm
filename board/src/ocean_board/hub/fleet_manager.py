from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from ocean_board.config import AppConfig
from ocean_board.protocol import CarPoseSnapshot, CarTelemetry, clamp_axis

logger = logging.getLogger(__name__)

# Game state -> SparkBot LCD emotion & status presets
GAME_EMOTION_PRESETS: dict[str, tuple[str, str, str]] = {
    "idle": ("neutral", "STANDBY", ""),
    "selected": ("loving", "SELECTED", "popup"),
    "playing": ("cool", "PLAYING", ""),
    "ai_cruising": ("thinking", "AI BOT", ""),
    "scored": ("laughing", "SCORED!", "success"),
    "arm_busy": ("surprised", "ARM BUSY", ""),
    "paused": ("sleepy", "PAUSED", ""),
    "estop": ("shocked", "E-STOP!", "vibration"),
    "victory": ("happy", "VICTORY!", "success"),
}


@dataclass
class CarSlot:
    car_id: str
    role: str
    marker_id: int
    configured_mac: str = ""
    ws: Any = None
    mac: str = ""
    telemetry: CarTelemetry | None = None
    last_seen_ts: float = 0.0
    last_cmd_ts: float = 0.0
    last_motion: tuple[float, float] = (0.0, 0.0)
    locked: bool = False
    claimed_by: str = ""
    pose: CarPoseSnapshot = field(default_factory=CarPoseSnapshot)

    @property
    def online(self) -> bool:
        return self.ws is not None and (time.monotonic() - self.last_seen_ts) < 5.0


class FleetManager:
    """Manages the 5 uniform-firmware ESP32 SparkBots (A1..A4 player, A5 AI bot)."""

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._slots: dict[str, CarSlot] = {
            car_id: CarSlot(
                car_id=car_id,
                role=defn.role,
                marker_id=defn.marker_id,
                configured_mac=defn.mac.strip().lower(),
            )
            for car_id, defn in config.cars.items()
        }
        self._ws_to_car: dict[int, str] = {}

    def get_slot(self, car_id: str) -> CarSlot | None:
        return self._slots.get(car_id)

    def all_slots(self) -> dict[str, CarSlot]:
        return self._slots

    def _resolve_car_id(self, tel: CarTelemetry) -> str | None:
        cid = tel.car_id.strip().upper()
        if cid in self._slots:
            return cid

        mac = tel.mac.strip().lower()
        if mac:
            for slot_id, slot in self._slots.items():
                if slot.configured_mac and slot.configured_mac == mac:
                    return slot_id
            for slot_id, slot in self._slots.items():
                if slot.mac and slot.mac == mac:
                    return slot_id

        # Auto-assign first unoccupied slot for rapid zero-config testing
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

            # Sync logical car_id to ESP32 NVS if unassigned or mismatched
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

    async def send_move(self, car_id: str, x: float, y: float, source: str = "player") -> bool:
        slot = self._slots.get(car_id)
        if not slot or slot.ws is None:
            return False
        if source == "player" and slot.role != "player":
            return False
        if slot.locked:
            await self.send_stop(car_id)
            return False

        cx, cy = clamp_axis(x), clamp_axis(y)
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
        if event in ("selected", "scored"):
            return await self.send_shake(
                car_id,
                emotion=emotion,
                status=status,
                message=message,
                sound=sound,
            )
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
