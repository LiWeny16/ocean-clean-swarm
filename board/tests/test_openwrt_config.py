from __future__ import annotations

import json
from pathlib import Path

from ocean_board.config import load_config
from ocean_board.openwrt_config import apply_openwrt_config, sync_config_from_openwrt


def test_apply_openwrt_config_updates_services_and_cars() -> None:
    cfg = load_config()
    payload = json.loads(
        (Path(__file__).resolve().parents[1] / "config" / "ocean-config.json").read_text(
            encoding="utf-8"
        )
    )
    payload["services"]["rdk_hub"]["host"] = "192.168.1.150"
    payload["services"]["vbot"]["host"] = "192.168.1.155"
    payload["services"]["vbot"]["default_volume"] = 88
    payload["services"]["vbot"]["allow_locomotion"] = False
    payload["cars"]["AA:BB:CC:DD:EE:01"] = {
        "car_id": "A1",
        "display_name": "地瓜1号",
        "role": "player",
        "marker_id": 1,
        "enabled": True,
    }
    payload["cars"]["AA:BB:CC:DD:EE:99"] = {
        "car_id": "A2",
        "role": "player",
        "marker_id": 2,
        "enabled": False,
    }

    expected_by_id = {
        entry["car_id"]: mac.lower()
        for mac, entry in payload["cars"].items()
        if entry.get("enabled", True) and entry.get("car_id")
    }
    apply_openwrt_config(cfg, payload)

    assert cfg.network.rdk_ip == "192.168.1.150"
    assert cfg.dog.host == "192.168.1.155"
    assert cfg.dog.default_volume == 88
    assert cfg.dog.allow_locomotion is False
    assert cfg.cars["A1"].mac == "aa:bb:cc:dd:ee:01"
    assert cfg.cars["A1"].display_name == "地瓜1号"
    # Disabled entry must not overwrite A2's valid MAC
    assert cfg.cars["A2"].mac == expected_by_id["A2"]
    assert cfg.cars["A3"].mac == expected_by_id["A3"]
    assert cfg.cars["A4"].mac == expected_by_id["A4"]
    # A5 spare does not break the 4-slot arena config
    assert list(cfg.cars.keys()) == ["A1", "A2", "A3", "A4"]


def test_sync_config_from_openwrt_handles_unreachable_and_disabled() -> None:
    cfg = load_config()
    cfg.network.gateway_config_enabled = False
    assert sync_config_from_openwrt(cfg) is False

    cfg.network.gateway_config_enabled = True
    cfg.network.gateway_config_url = "http://127.0.0.1:9/nonexistent-ocean-config.json"
    cfg.network.gateway_config_timeout_s = 0.2
    assert sync_config_from_openwrt(cfg) is False
