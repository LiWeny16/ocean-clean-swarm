from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field


class NetworkConfig(BaseModel):
    rdk_ip: str = "192.168.1.221"
    gateway_ip: str = "192.168.1.1"
    wifi_ssid: str = "OpenNet-2.4G"
    ws_host: str = "0.0.0.0"
    ws_port: int = 8765
    udp_discover_port: int = 8766


class CameraConfig(BaseModel):
    backend: Literal["auto", "orbbec", "opencv", "mock"] = "auto"
    device_index: int = 0
    width: int = 1280
    height: int = 720
    fps: int = 30
    aruco_dict: str = "DICT_4X4_50"
    marker_size_m: float = 0.02


class ZoneConfig(BaseModel):
    trash_type: str
    points_awarded: int = 10
    polygon: list[tuple[float, float]]


class ArenaConfig(BaseModel):
    width_m: float = 2.0
    height_m: float = 1.5
    corner_marker_ids: list[int] = Field(default_factory=lambda: [10, 11, 12, 13])
    zones: dict[str, ZoneConfig] = Field(default_factory=dict)


class CarDefinition(BaseModel):
    role: Literal["player", "ai_bot"] = "player"
    marker_id: int
    mac: str = ""


class ArmConfig(BaseModel):
    mode: Literal["hub", "client"] = "hub"
    endpoints: dict[str, str] = Field(default_factory=lambda: {"piper_x": "", "a03": ""})


class DogConfig(BaseModel):
    host: str = "192.168.1.116"
    default_volume: int = 95
    allow_locomotion: bool = True


class GameConfig(BaseModel):
    loop_hz: float = 15.0
    state_broadcast_hz: float = 8.0
    player_cmd_timeout_s: float = 0.8


class AppConfig(BaseModel):
    network: NetworkConfig = Field(default_factory=NetworkConfig)
    camera: CameraConfig = Field(default_factory=CameraConfig)
    arena: ArenaConfig = Field(default_factory=ArenaConfig)
    cars: dict[str, CarDefinition] = Field(default_factory=dict)
    arms: ArmConfig = Field(default_factory=ArmConfig)
    dog: DogConfig = Field(default_factory=DogConfig)
    game: GameConfig = Field(default_factory=GameConfig)


def default_config_path() -> Path:
    return Path(__file__).resolve().parents[2] / "config" / "arena.yaml"


def load_config(path: str | Path | None = None) -> AppConfig:
    cfg_path = Path(path) if path else default_config_path()
    with cfg_path.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    return AppConfig.model_validate(raw)
