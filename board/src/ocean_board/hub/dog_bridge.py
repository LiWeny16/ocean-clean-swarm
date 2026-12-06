from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from ocean_board.config import AppConfig

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DogReactionPreset:
    emotion_mode: int
    led_rgb: tuple[int, int, int]
    led_mode: int  # 0=fixed, 2=breathing, 3=flashing, 4=circle_flash, 5=pulse
    motion: str    # nod | shake_head | droop | cheer_wiggle | none
    default_text: str


# Emotion IDs verified against Vbot /display_node/get_supported_emotions
DOG_REACTION_PRESETS: dict[str, DogReactionPreset] = {
    "welcome": DogReactionPreset(
        emotion_mode=88,  # 088_WAVE
        led_rgb=(0, 210, 255),
        led_mode=2,
        motion="nod",
        default_text="海洋垃圾分类挑战赛准备就绪，小车手们加油呀！",
    ),
    "cheer": DogReactionPreset(
        emotion_mode=81,  # 081_CHEER
        led_rgb=(0, 255, 120),
        led_mode=3,
        motion="cheer_wiggle",
        default_text="太棒了！你们配合得真不错！",
    ),
    "scored": DogReactionPreset(
        emotion_mode=70,  # 070_EXCITED
        led_rgb=(255, 215, 0),
        led_mode=4,
        motion="cheer_wiggle",
        default_text="耶！分类投递成功，你很棒！",
    ),
    "victory": DogReactionPreset(
        emotion_mode=53,  # 053_fireworks
        led_rgb=(255, 200, 0),
        led_mode=4,
        motion="cheer_wiggle",
        default_text="太厉害了！全员通关，你们真是环保小英雄！",
    ),
    "sad": DogReactionPreset(
        emotion_mode=58,  # 058_SAD
        led_rgb=(40, 90, 255),
        led_mode=2,
        motion="droop",
        default_text="哎呀，这里放错扣分了，好伤心呀！",
    ),
    "penalty": DogReactionPreset(
        emotion_mode=65,  # 065_SAD
        led_rgb=(255, 40, 60),
        led_mode=5,
        motion="droop",
        default_text="扣分啦！你行不行呀，不行让我来玩！",
    ),
    "taunt": DogReactionPreset(
        emotion_mode=43,  # 043_shake_head
        led_rgb=(255, 130, 0),
        led_mode=5,
        motion="shake_head",
        default_text="你行不行呀，不行让我来玩！",
    ),
}


class DogBridge:
    """WebSocket bridge for Vbot robot dog (192.168.1.116) game feedback & loud TTS."""

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._ws: Any = None
        self._dog_id: str = "vbot"
        self._last_event: str = ""
        self._loco_action: str = ""
        self._stopped = False
        self._host_control = False
        self._stop_epoch = 0
        self._resume_ack: asyncio.Future[bool] | None = None

    @property
    def online(self) -> bool:
        # The Hub's WebSocket ping timeout calls on_disconnected for stale links.
        return self._ws is not None

    async def handle_message(self, ws: Any, raw: dict[str, Any]) -> None:
        msg_type = raw.get("type")
        if msg_type == "dog_register":
            self._ws = ws
            self._dog_id = str(raw.get("dog_id", "vbot"))
            self._loco_action = str(raw.get("loco_action", ""))
            self._host_control = raw.get("host_control") is True
            logger.info("Robot dog '%s' online (loco=%s)", self._dog_id, self._loco_action)
            await ws.send(json.dumps({"type": "dog_register_ack", "ok": True, "dog_id": self._dog_id}))
            if self._host_control:
                await self._send_control("stop" if self._stopped else "sync")
        elif msg_type == "dog_state" and self._ws is ws:
            self._loco_action = str(raw.get("loco_action", self._loco_action))
        elif msg_type == "dog_ack" and self._ws is ws:
            logger.debug("Dog ack: %s", raw)
        elif msg_type == "dog_control_ack" and self._ws is ws:
            if raw.get("stopped") is True:
                self._stopped = True
            if raw.get("action") == "resume" and self._resume_ack and not self._resume_ack.done():
                self._resume_ack.set_result(raw.get("stopped") is False)

    def on_disconnected(self, ws: Any) -> None:
        if self._ws is ws:
            self._ws = None
            self._host_control = False
            self._cancel_resume()
            logger.warning("Robot dog '%s' disconnected", self._dog_id)

    async def react(
        self,
        event: str,
        text: str = "",
        volume: int | None = None,
        allow_locomotion: bool | None = None,
    ) -> bool:
        if self._ws is None or self._stopped:
            return False
        preset = DOG_REACTION_PRESETS.get(event, DOG_REACTION_PRESETS["cheer"])
        payload = {
            "type": "dog_react",
            "req_id": f"dog-{uuid.uuid4().hex[:8]}",
            "event": event,
            "emotion_mode": preset.emotion_mode,
            "led_rgb": list(preset.led_rgb),
            "led_mode": preset.led_mode,
            "motion": preset.motion,
            "text": text or preset.default_text,
            "volume": int(volume if volume is not None else self._config.dog.default_volume),
            "allow_locomotion": bool(
                self._config.dog.allow_locomotion if allow_locomotion is None else allow_locomotion
            ),
        }
        try:
            await self._ws.send(json.dumps(payload, ensure_ascii=False))
            self._last_event = event
            return True
        except Exception as exc:
            logger.warning("Failed sending reaction to dog: %s", exc)
            return False

    async def legacy_recycle(self, car_id: str, label: str, points: int) -> None:
        # The current arena host reads the same awards as the phones.
        if not self._host_control:
            await self.react("scored", text=f"{car_id} 分类成功，投进{label}区，加{points}分！")

    async def _send_control(self, action: str) -> bool:
        if self._ws is None or not self._host_control:
            return False
        try:
            await asyncio.wait_for(self._ws.send(json.dumps({"type": "dog_control", "action": action})), timeout=0.6)
            return True
        except Exception as exc:
            logger.warning("Failed sending Vbot control %s: %s", action, exc)
            return False

    async def stop(self) -> bool:
        self._stop_epoch += 1
        self._stopped = True
        self._cancel_resume()
        return await self._send_control("stop")

    def _cancel_resume(self) -> None:
        if self._resume_ack and not self._resume_ack.done():
            self._resume_ack.set_result(False)

    async def resume(self) -> bool:
        if not self._host_control or not self.online or self._resume_ack is not None:
            return False
        epoch = self._stop_epoch
        pending = asyncio.get_running_loop().create_future()
        self._resume_ack = pending
        try:
            if not await self._send_control("resume"):
                return False
            confirmed = await asyncio.wait_for(pending, timeout=1.5) and epoch == self._stop_epoch
            if confirmed:
                self._stopped = False
            return confirmed
        except asyncio.TimeoutError:
            return False
        finally:
            self._resume_ack = None

    def snapshot(self) -> dict[str, Any]:
        return {
            "online": self.online,
            "dog_id": self._dog_id,
            "loco_action": self._loco_action,
            "last_event": self._last_event,
            "stopped": self._stopped,
            "host_control": self._host_control,
        }
