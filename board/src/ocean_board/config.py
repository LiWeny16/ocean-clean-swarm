from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

CarRole = Literal["player", "ai_safe", "ai_risky", "ai_current"]


class NetworkConfig(BaseModel):
    rdk_ip: str = "192.168.1.221"
    gateway_ip: str = "192.168.1.1"
    wifi_ssid: str = "OpenNet-2.4G"
    ws_host: str = "0.0.0.0"
    ws_port: int = 8765
    udp_discover_port: int = 8766
    web_port: int = 8080


class CameraConfig(BaseModel):
    backend: Literal["auto", "orbbec", "opencv", "mock"] = "auto"
    device_index: int = 0
    width: int = 1280
    height: int = 720
    fps: int = 30
    aruco_dict: str = "DICT_4X4_50"
    marker_size_m: float = 0.02


class IslandConfig(BaseModel):
    name: str
    rect: tuple[float, float, float, float]


class WhirlpoolConfig(BaseModel):
    cx: float = 0.42
    cy: float = 0.70
    rx: float = 0.16
    ry: float = 0.07


class ZoneConfig(BaseModel):
    label: str = "A"
    multiplier: int = 1
    polygon: list[tuple[float, float]]


class ArenaConfig(BaseModel):
    width_m: float = 1.80
    height_m: float = 0.90
    corner_marker_ids: list[int] = Field(default_factory=lambda: [10, 11, 12, 13])
    harbor_rect: tuple[float, float, float, float] = (0.0, 0.17, 0.14, 0.73)
    buoy_y_min: float = 0.04
    buoy_y_max: float = 0.86
    islands: list[IslandConfig] = Field(default_factory=list)
    whirlpool: WhirlpoolConfig = Field(default_factory=WhirlpoolConfig)
    arm_zone_rect: tuple[float, float, float, float] = (0.815, 0.365, 0.985, 0.535)
    zones: dict[str, ZoneConfig] = Field(default_factory=dict)


class TrashTypeConfig(BaseModel):
    base_points: int = 1


class CarDefinition(BaseModel):
    role: CarRole = "player"
    marker_id: int
    mac: str = ""


class ArmConfig(BaseModel):
    mode: Literal["hub", "client"] = "hub"
    endpoints: dict[str, str] = Field(default_factory=lambda: {"piper_x": "", "a03": ""})


class DogConfig(BaseModel):
    host: str = "192.168.1.116"
    default_volume: int = 95
    allow_locomotion: bool = True


class PenaltyConfig(BaseModel):
    car_size_m: float = 0.07
    area_threshold: float = 0.30
    debounce_s: float = 0.20
    penalty_duration_s: float = 3.0
    recovery_speed_cap: float = 0.50
    exit_confirm_s: float = 0.50


class GameConfig(BaseModel):
    duration_s: float = 100.0
    score_settle_s: float = 1.5
    spawn_40s_at_elapsed: float = 40.0
    spawn_70s_at_elapsed: float = 70.0
    min_trash_for_70s_refill: int = 3
    loop_hz: float = 15.0
    state_broadcast_hz: float = 8.0
    player_cmd_timeout_s: float = 0.8


class AppConfig(BaseModel):
    network: NetworkConfig = Field(default_factory=NetworkConfig)
    camera: CameraConfig = Field(default_factory=CameraConfig)
    arena: ArenaConfig = Field(default_factory=ArenaConfig)
    trash_types: dict[str, TrashTypeConfig] = Field(
        default_factory=lambda: {
            "plastic": TrashTypeConfig(base_points=1),
            "net": TrashTypeConfig(base_points=2),
            "bonus": TrashTypeConfig(base_points=4),
        }
    )
    cars: dict[str, CarDefinition] = Field(default_factory=dict)
    arms: ArmConfig = Field(default_factory=ArmConfig)
    dog: DogConfig = Field(default_factory=DogConfig)
    penalty: PenaltyConfig = Field(default_factory=PenaltyConfig)
    game: GameConfig = Field(default_factory=GameConfig)


def default_config_path() -> Path:
    return Path(__file__).resolve().parents[2] / "config" / "arena.yaml"


def load_config(path: str | Path | None = None) -> AppConfig:
    cfg_path = Path(path) if path else default_config_path()
    with cfg_path.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    return AppConfig.model_validate(raw)
