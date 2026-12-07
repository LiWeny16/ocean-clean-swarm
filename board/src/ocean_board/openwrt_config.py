from __future__ import annotations

import json
import logging
import urllib.request
from typing import Any

from ocean_board.config import AppConfig

logger = logging.getLogger(__name__)


def fetch_openwrt_config(url: str, timeout_s: float = 1.5) -> dict[str, Any] | None:
    """Fetch shared LAN device & service configuration from the OpenWrt gateway."""
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
            if getattr(resp, "status", 200) != 200:
                return None
            raw = resp.read().decode("utf-8")
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except Exception as exc:
        logger.debug("OpenWrt config fetch skipped (%s): %s", url, exc)
        return None


def apply_openwrt_config(cfg: AppConfig, payload: dict[str, Any]) -> AppConfig:
    """Merge OpenWrt public service & MAC-car mapping into runtime AppConfig."""
    services = payload.get("services")
    if isinstance(services, dict):
        rdk_hub = services.get("rdk_hub")
        if isinstance(rdk_hub, dict):
            host = str(rdk_hub.get("host") or "").strip()
            if host:
                cfg.network.rdk_ip = host
            for key, attr in (
                ("ws_port", "ws_port"),
                ("udp_discover_port", "udp_discover_port"),
                ("web_port", "web_port"),
            ):
                val = rdk_hub.get(key)
                if isinstance(val, int) and 1 <= val <= 65535:
                    setattr(cfg.network, attr, val)

        vbot = services.get("vbot")
        if isinstance(vbot, dict):
            vbot_host = str(vbot.get("host") or "").strip()
            if vbot_host:
                cfg.dog.host = vbot_host
            vol = vbot.get("default_volume")
            if isinstance(vol, int) and 0 <= vol <= 100:
                cfg.dog.default_volume = vol
            allow_loco = vbot.get("allow_locomotion")
            if isinstance(allow_loco, bool):
                cfg.dog.allow_locomotion = allow_loco

    cars = payload.get("cars")
    if isinstance(cars, dict):
        for raw_mac, entry in cars.items():
            if not isinstance(entry, dict):
                continue
            if entry.get("enabled") is False:
                continue
            car_id = str(entry.get("car_id") or "").strip().upper()
            if not car_id or car_id not in cfg.cars:
                continue
            mac = str(raw_mac).strip().lower()
            slot = cfg.cars[car_id]
            if mac:
                slot.mac = mac
            display_name = str(entry.get("display_name") or "").strip()
            if display_name:
                slot.display_name = display_name
            role = str(entry.get("role") or "").strip()
            if role in ("player", "ai_safe", "ai_risky"):
                slot.role = role  # type: ignore[assignment]
            marker_id = entry.get("marker_id")
            if isinstance(marker_id, int) and marker_id > 0:
                slot.marker_id = marker_id

    return cfg


def sync_config_from_openwrt(cfg: AppConfig) -> bool:
    """Fetch and apply OpenWrt gateway config into AppConfig if enabled and reachable."""
    if not cfg.network.gateway_config_enabled:
        return False
    url = cfg.network.gateway_config_url.strip() or (
        f"http://{cfg.network.gateway_ip}/ocean-config.json"
    )
    payload = fetch_openwrt_config(url, timeout_s=cfg.network.gateway_config_timeout_s)
    if payload is None:
        return False
    apply_openwrt_config(cfg, payload)
    logger.info("Synced runtime device table from OpenWrt gateway: %s", url)
    return True
