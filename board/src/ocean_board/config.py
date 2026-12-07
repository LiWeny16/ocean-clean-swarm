from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, field_validator

CarRole = Literal["player", "ai_safe", "ai_risky"]
TrashType = Literal["foam", "bottle_cap", "fishing_net"]


class NetworkConfig(BaseModel):
    rdk_ip: str = "192.168.1.117"
    gateway_ip: str = "192.168.1.1"
    gateway_config_enabled: bool = True
    gateway_config_url: str = ""
    gateway_config_timeout_s: float = Field(default=1.5, gt=0)
    wifi_ssid: str = "OpenNet-2.4G"
    wifi_hint: str = "OpenNet-2.4G / OpenNet 5G"
    ws_host: str = "0.0.0.0"
    ws_port: int = 8765
    udp_discover_port: int = 8766
    web_port: int = 8080
    lan_only: bool = True
    admin_pin_env: str = "OCEAN_ADMIN_PIN"
    car_telemetry_timeout_s: float = Field(default=5.0, gt=0)
    car_send_timeout_s: float = Field(default=0.35, gt=0)


class CameraConfig(BaseModel):
    backend: Literal["auto", "orbbec", "opencv", "mock"] = "auto"
    device_index: int = 0
    device_path: str | None = None
    width: int = 1280
    height: int = 720
    fps: int = 30
    aruco_dict: str = "DICT_4X4_50"
    marker_size_m: float = 0.02
    calibration_max_age_s: float = Field(default=3.0, gt=0)
    corner_marker_rect_m: tuple[FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat] | None = None
    # Parallel tag and floor planes yield a uniform scale and translation after
    # the floor homography. Floor-level props and the corner tags use no correction.
    roof_scale: float = Field(default=1.0, gt=0, le=1)
    roof_offset_m: tuple[FiniteFloat, FiniteFloat] = (0.0, 0.0)
    detector_profile: Literal["auto", "fiducial", "real"] = "auto"

    @field_validator("corner_marker_rect_m")
    @classmethod
    def _validate_corner_marker_rect(
        cls, rect: tuple[float, float, float, float] | None
    ) -> tuple[float, float, float, float] | None:
        if rect is not None:
            left, bottom, right, top = rect
            if left >= right or bottom >= top:
                raise ValueError("corner marker rectangle must have positive width and height")
        return rect


class IslandConfig(BaseModel):
    name: str
    rect: tuple[float, float, float, float]


class WhirlpoolConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    cx: float = 0.50
    cy: float = 0.45
    rx: float = 0.16
    ry: float = 0.07
    lower_ry: float | None = Field(default=None, gt=0)
    lower_edge_reference_m: tuple[FiniteFloat, FiniteFloat] | None = None


class ZoneConfig(BaseModel):
    label: str
    trash_type: TrashType
    score: int = Field(gt=0)
    polygon: list[tuple[float, float]]
    exclude: list[str] = Field(default_factory=list)

    @property
    def rect(self) -> tuple[float, float, float, float]:
        xs, ys = zip(*self.polygon)
        return min(xs), min(ys), max(xs), max(ys)


class ArenaConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    width_m: float = 1.80
    height_m: float = 0.90
    corner_marker_ids: list[int] = Field(default_factory=lambda: [10, 11, 12, 13])
    harbor_rect: tuple[float, float, float, float] = (0.03, 0.17, 0.17, 0.73)
    buoy_y_min: float = 0.05
    buoy_y_max: float = 0.85
    islands: list[IslandConfig] = Field(default_factory=list)
    whirlpool: WhirlpoolConfig = Field(default_factory=WhirlpoolConfig)
    arm_zone_rect: tuple[float, float, float, float] = (0.815, 0.365, 0.985, 0.535)
    zones: dict[str, ZoneConfig] = Field(default_factory=dict)
    drive_rect_m: tuple[FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat] | None = None


class TrashTypeConfig(BaseModel):
    points: int = Field(gt=0)


class PatrolConfig(BaseModel):
    roof_yaw_offset_deg: FiniteFloat = 0.0
    turn_sign: Literal[-1, 1] = -1
    throttle: float = Field(default=0.38, gt=0, le=1)


class CarDefinition(BaseModel):
    role: CarRole = "player"
    marker_id: int
    mac: str = ""
    display_name: str = ""
    spawn: tuple[float, float] = (0.1, 0.69)
    patrol: PatrolConfig | None = None


def default_car_display_name(car_id: str) -> str:
    clean = car_id.strip().upper()
    if clean.startswith("A") and clean[1:].isdigit():
        return f"地瓜{clean[1:]}号"
    return clean or "地瓜号"


class ArmConfig(BaseModel):
    mode: Literal["hub", "client"] = "hub"
    endpoints: dict[str, str] = Field(
        default_factory=lambda: {"piper_x": "", "a03": ""}
    )
    # Calibrate these in runtime coordinates (bottom-left, metres) before live arm use.
    safe_drop_points: list[tuple[float, float]] = Field(default_factory=list)
    swept_rect: tuple[float, float, float, float] | None = None


class DogConfig(BaseModel):
    host: str = "192.168.1.118"
    default_volume: int = 95
    allow_locomotion: bool = True


class PenaltyConfig(BaseModel):
    car_size_m: float = 0.08
    area_threshold: float = 0.30
    debounce_s: float = 0.20
    penalty_duration_s: float = 3.0
    immunity_s: float = Field(default=3.0, gt=0)


class GameConfig(BaseModel):
    default_mode: Literal["open", "2p2ai", "3p1ai", "4p0ai"] = "2p2ai"
    continuous_demo: bool = False
    duration_s: float = Field(default=100.0, gt=0)
    score_settle_s: float = 1.5
    move_jitter_m: float = Field(default=0.006, ge=0)
    min_push_distance_m: float = Field(default=0.025, ge=0)
    require_full_containment: bool = True
    require_origin_outside_zone: bool = True
    spawn_40s_at_elapsed: float = 40.0
    spawn_70s_at_elapsed: float = 70.0
    min_trash_for_70s_refill: int = 3
    extra_refill_enabled: bool = False
    initial_per_type: int = Field(default=2, ge=0)
    refill_per_type: int = Field(default=1, ge=0)
    # Mock/demo only: a disconnected arm must never report a live spawn as successful.
    manual_trash_setup: bool = False
    loop_hz: float = 15.0
    state_broadcast_hz: float = 8.0
    player_cmd_timeout_s: float = 0.8


class AppConfig(BaseModel):
    network: NetworkConfig = Field(default_factory=NetworkConfig)
    camera: CameraConfig = Field(default_factory=CameraConfig)
    arena: ArenaConfig = Field(default_factory=ArenaConfig)
    trash_types: dict[str, TrashTypeConfig] = Field(
        default_factory=lambda: {
            "foam": TrashTypeConfig(points=2),
            "bottle_cap": TrashTypeConfig(points=4),
            "fishing_net": TrashTypeConfig(points=6),
        }
    )
    cars: dict[str, CarDefinition] = Field(default_factory=dict)
    arms: ArmConfig = Field(default_factory=ArmConfig)
    dog: DogConfig = Field(default_factory=DogConfig)
    penalty: PenaltyConfig = Field(default_factory=PenaltyConfig)
    game: GameConfig = Field(default_factory=GameConfig)


def default_config_path() -> Path:
    return Path(__file__).resolve().parents[2] / "config" / "arena.yaml"


def apply_print_map(raw: dict, source: dict) -> dict:
    """Convert the print contract (top-left cm) once to runtime bottom-left metres."""
    m = source["map"]
    if (m["origin"], m["x_direction"], m["y_direction"]) != (
        "top_left",
        "right",
        "down",
    ):
        raise ValueError("Unsupported print-map coordinate system")
    h = m["height_cm"]

    def point(p):
        return round(p[0] / 100, 6), round((h - p[1]) / 100, 6)

    def rect(element):
        cx, cy = element["center_cm"]
        w, ht = element["size_cm"]
        x0, y1 = point((cx - w / 2, cy - ht / 2))
        x1, y0 = point((cx + w / 2, cy + ht / 2))
        return x0, y0, x1, y1

    names = {
        "upper_a": "A_top",
        "lower_a": "A_bot",
        "lower_b": "B_bot",
        "lower_c": "C_bot",
    }
    zones = {}
    types = {}
    for z in source["scoring_zones"]:
        x0, y0, x1, y1 = rect(z)
        name = names[z["id"]]
        zones[name] = dict(
            label=name[0],
            trash_type=z["trash_type"],
            score=z["score"],
            polygon=[(x0, y0), (x1, y0), (x1, y1), (x0, y1)],
            exclude=[names[e] for e in z["exclude"]],
        )
        types[z["trash_type"]] = {"points": z["score"]}
    wp = source["whirlpool"]
    cx, cy = point(wp["center_cm"])
    raw["arena"] = {
        **raw.get("arena", {}),
        "width_m": m["width_cm"] / 100,
        "height_m": h / 100,
        "harbor_rect": rect(source["harbor"]),
        "buoy_y_min": point((0, source["boundaries"]["bottom_y_cm"]))[1],
        "buoy_y_max": point((0, source["boundaries"]["top_y_cm"]))[1],
        "islands": [{"name": i["id"], "rect": rect(i)} for i in source["islands"]],
        "arm_zone_rect": rect(source["robot_arm"]),
        "zones": zones,
        "whirlpool": dict(
            cx=cx, cy=cy, rx=wp["radius_cm"][0] / 100, ry=wp["radius_cm"][1] / 100
        ),
    }
    raw["trash_types"] = types
    v = source["vehicle"]
    if len(raw["cars"]) != v["count"] or v["width_cm"] != v["height_cm"]:
        raise ValueError(
            "Map requires four square vehicles matching configured car slots"
        )
    for car, p in zip(raw["cars"].values(), v["spawn_centers_cm"]):
        car["spawn"] = point(p)
    rules = source["hazard_rules"]
    raw["penalty"] = dict(
        car_size_m=v["width_cm"] / 100,
        area_threshold=rules["overlap_threshold"],
        debounce_s=rules["debounce_seconds"],
        penalty_duration_s=rules["penalty_seconds"],
        immunity_s=rules.get("immunity_seconds", 3.0),
    )
    raw.setdefault("game", {})["score_settle_s"] = source["scoring_rules"][
        "settle_seconds"
    ]
    return raw


def load_config(path: str | Path | None = None) -> AppConfig:
    cfg_path = Path(path) if path else default_config_path()
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    if map_path := raw.pop("map_file", None):
        source = json.loads((cfg_path.parent / map_path).read_text(encoding="utf-8"))
        raw = apply_print_map(raw, source)
    if survey_path := raw.pop("field_survey_file", None):
        survey_file = Path(survey_path)
        if not survey_file.is_absolute():
            survey_file = cfg_path.parent / survey_file
        survey = json.loads(survey_file.read_text(encoding="utf-8"))
        raw.setdefault("camera", {}).update(survey.get("camera", {}))
        raw.setdefault("arena", {}).update(survey.get("arena", {}))
        for car, marker in (survey.get("markers") or {}).items():
            if car in raw.get("cars", {}):
                raw["cars"][car]["marker_id"] = marker
        for name, rect_m in (survey.get("zone_rects_m") or {}).items():
            x0, y0, x1, y1 = rect_m
            if x0 >= x1 or y0 >= y1:
                raise ValueError(f"Invalid surveyed zone {name}")
            raw["arena"]["zones"][name]["polygon"] = [
                (x0, y0),
                (x1, y0),
                (x1, y1),
                (x0, y1),
            ]
        for name, ttype in (survey.get("zone_types") or {}).items():
            zone = raw.get("arena", {}).get("zones", {}).get(name)
            if zone is not None:
                zone["trash_type"] = ttype
                if ttype in raw.get("trash_types", {}):
                    zone["score"] = raw["trash_types"][ttype]["points"]
    return AppConfig.model_validate(raw)
