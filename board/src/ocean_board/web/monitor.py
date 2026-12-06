from __future__ import annotations

import asyncio
import contextlib
import importlib.metadata
import json
import logging
import os
import platform
import re
import socket
import subprocess
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ocean_board.config import AppConfig
from ocean_board.edge_agent import (
    V4L2Reader,
    discover_v4l2_color_devices,
    read_system_metrics,
)

logger = logging.getLogger(__name__)

_PING_TIME_RE = re.compile(r"time[=<]\s*([\d.]+)\s*ms", re.IGNORECASE)


def parse_ip_neigh(output: str) -> list[dict[str, str]]:
    """Parse Linux `ip neigh show` output into structured neighbor entries."""
    entries: list[dict[str, str]] = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split()
        ip = parts[0]
        if ":" in ip and not ip.startswith("fe80::"):
            # Skip non-link-local IPv6 unless useful; keep IPv4 primary
            continue
        if ":" in ip:
            continue
        dev = ""
        mac = ""
        state = parts[-1] if parts else ""
        for idx, tok in enumerate(parts):
            if tok == "dev" and idx + 1 < len(parts):
                dev = parts[idx + 1]
            elif tok == "lladdr" and idx + 1 < len(parts):
                mac = parts[idx + 1].lower()
        entries.append({"ip": ip, "dev": dev, "mac": mac, "state": state})
    return entries


def parse_ping_rtt_ms(output: str) -> float | None:
    """Extract ping RTT in milliseconds from ping stdout."""
    m = _PING_TIME_RE.search(output)
    if not m:
        return None
    try:
        return round(float(m.group(1)), 2)
    except ValueError:
        return None


def load_ocean_config_json(config_dir: Path | None = None) -> dict[str, Any]:
    """Load board/config/ocean-config.json if present."""
    candidates: list[Path] = []
    if config_dir is not None:
        candidates.append(config_dir / "ocean-config.json")
    candidates.append(Path(__file__).resolve().parents[3] / "config" / "ocean-config.json")
    for path in candidates:
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception as exc:
                logger.debug("Failed to parse %s: %s", path, exc)
    return {}


async def probe_icmp_ping(ip: str, timeout_s: float = 0.9) -> tuple[bool, float | None]:
    """Ping a host once without blocking the asyncio event loop."""
    if not ip:
        return False, None
    is_win = platform.system().lower().startswith("win")
    if is_win:
        cmd = ["ping", "-n", "1", "-w", str(max(200, int(timeout_s * 1000))), ip]
    else:
        cmd = ["ping", "-c", "1", "-W", str(max(1, int(round(timeout_s)))), ip]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        stdout_b, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_s + 1.0)
        text = stdout_b.decode("utf-8", errors="ignore")
        ok = proc.returncode == 0
        rtt = parse_ping_rtt_ms(text) if ok else None
        return ok, rtt
    except Exception:
        return False, None


async def probe_tcp_port(host: str, port: int, timeout_s: float = 0.4) -> bool:
    """Return True if host:port accepts TCP connections."""
    if not host or port <= 0:
        return False
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout_s)
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
        return True
    except Exception:
        return False


def _read_listening_ports_sync() -> list[dict[str, Any]]:
    """Inspect local listening TCP sockets via `ss -tln` on Linux."""
    if platform.system().lower().startswith("win"):
        return []
    try:
        res = subprocess.run(["ss", "-tln"], capture_output=True, text=True, timeout=1.5)
        if res.returncode != 0:
            return []
        ports: list[dict[str, Any]] = []
        seen: set[int] = set()
        for line in res.stdout.splitlines()[1:]:
            parts = line.split()
            if len(parts) < 4:
                continue
            local = parts[3]
            if ":" not in local:
                continue
            port_s = local.rsplit(":", 1)[-1]
            if not port_s.isdigit():
                continue
            port = int(port_s)
            if port in seen:
                continue
            seen.add(port)
            ports.append({"port": port, "addr": local})
        ports.sort(key=lambda item: item["port"])
        return ports
    except Exception:
        return []


def _read_ip_neigh_sync() -> list[dict[str, str]]:
    if platform.system().lower().startswith("win"):
        return []
    try:
        res = subprocess.run(["ip", "neigh", "show"], capture_output=True, text=True, timeout=1.5)
        if res.returncode != 0:
            return []
        return parse_ip_neigh(res.stdout)
    except Exception:
        return []


def _read_wifi_ssid_sync() -> str:
    if platform.system().lower().startswith("win"):
        return ""
    try:
        res = subprocess.run(["iwgetid", "-r"], capture_output=True, text=True, timeout=1.0)
        if res.returncode == 0:
            return res.stdout.strip()
    except Exception:
        pass
    return ""


@dataclass
class LanHostTarget:
    host_id: str
    label: str
    role: str
    ip: str
    mac: str = ""
    ports: tuple[int, ...] = ()


class LanMonitor:
    """Periodic non-blocking LAN host, ARP neighbor, and S100 system monitor."""

    def __init__(
        self,
        config: AppConfig,
        ocean_cfg: dict[str, Any] | None = None,
        state_provider: Callable[[str | None], dict[str, Any]] | None = None,
        interval_s: float = 3.0,
    ) -> None:
        self._config = config
        self._ocean_cfg = ocean_cfg if ocean_cfg is not None else load_ocean_config_json()
        self._state_provider = state_provider
        self._interval_s = max(1.5, interval_s)
        self._task: asyncio.Task[None] | None = None
        self._snapshot: dict[str, Any] = {
            "ts": 0.0,
            "wifi_ssid": config.network.wifi_ssid,
            "system": read_system_metrics(),
            "hosts": [],
            "neighbors": [],
            "listening_ports": [],
            "ip_by_mac": {},
            "edge_nodes": {},
        }

    def snapshot(self) -> dict[str, Any]:
        return self._snapshot

    def _x5_ip(self) -> str:
        services = self._ocean_cfg.get("services") or {}
        return str((services.get("rdk_x5_le") or {}).get("host") or "192.168.1.192").strip()

    @staticmethod
    def _fetch_json_sync(url: str, timeout_s: float = 0.8) -> dict[str, Any] | None:
        try:
            with urllib.request.urlopen(url, timeout=timeout_s) as resp:
                if getattr(resp, "status", 200) != 200:
                    return None
                data = json.loads(resp.read().decode("utf-8"))
                return data if isinstance(data, dict) else None
        except Exception:
            return None

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def refresh_once(self) -> dict[str, Any]:
        neighbors, ports, wifi_ssid = await asyncio.gather(
            asyncio.to_thread(_read_ip_neigh_sync),
            asyncio.to_thread(_read_listening_ports_sync),
            asyncio.to_thread(_read_wifi_ssid_sync),
        )
        ip_by_mac = {n["mac"]: n["ip"] for n in neighbors if n.get("mac") and n.get("ip")}
        neigh_by_ip = {n["ip"]: n for n in neighbors if n.get("ip")}
        state = self._state_provider(None) if self._state_provider else {}
        cars_state = state.get("cars") or {}
        targets = self._collect_targets(cars_state, ip_by_mac)

        async def check_target(t: LanHostTarget) -> dict[str, Any]:
            if t.ip == self._config.network.rdk_ip or t.host_id == "rdk_s100":
                reachable, rtt_ms = True, 0.1
            elif t.ip:
                reachable, rtt_ms = await probe_icmp_ping(t.ip, timeout_s=0.8)
            else:
                reachable, rtt_ms = False, None

            port_states: dict[str, bool] = {}
            if t.ip and t.ports:
                results = await asyncio.gather(
                    *(probe_tcp_port(t.ip, p, timeout_s=0.35) for p in t.ports)
                )
                port_states = {str(p): ok for p, ok in zip(t.ports, results)}

            neigh = neigh_by_ip.get(t.ip, {})
            return {
                "id": t.host_id,
                "label": t.label,
                "role": t.role,
                "ip": t.ip,
                "mac": t.mac or neigh.get("mac", ""),
                "reachable": reachable,
                "rtt_ms": rtt_ms,
                "arp_state": neigh.get("state", ""),
                "ports": port_states,
            }

        hosts = list(await asyncio.gather(*(check_target(t) for t in targets)))
        hosts_by_id = {h["id"]: h for h in hosts}
        x5_ip = self._x5_ip()
        x5_host = hosts_by_id.get("rdk_x5", {})
        x5_agent = None
        if x5_host.get("ports", {}).get("8089"):
            x5_agent = await asyncio.to_thread(
                self._fetch_json_sync, f"http://{x5_ip}:8089/api/edge/status", 0.8
            )
        edge_nodes = {
            "rdk_x5": {
                "id": "rdk_x5",
                "label": "RDK X5",
                "ip": x5_ip,
                "ping_ok": bool(x5_host.get("reachable")),
                "rtt_ms": x5_host.get("rtt_ms"),
                "ports": x5_host.get("ports") or {},
                "agent_online": x5_agent is not None,
                "system": (x5_agent or {}).get("system") or {},
                "cameras": (x5_agent or {}).get("cameras") or [],
            }
        }
        self._snapshot = {
            "ts": round(time.time(), 2),
            "wifi_ssid": wifi_ssid or self._config.network.wifi_ssid,
            "system": await asyncio.to_thread(read_system_metrics),
            "hosts": hosts,
            "neighbors": neighbors,
            "listening_ports": ports,
            "ip_by_mac": ip_by_mac,
            "edge_nodes": edge_nodes,
        }
        return self._snapshot

    def _collect_targets(
        self,
        cars_state: dict[str, Any],
        ip_by_mac: dict[str, str],
    ) -> list[LanHostTarget]:
        x5_ip = self._x5_ip()
        targets: list[LanHostTarget] = [
            LanHostTarget("gateway", "OpenWrt 网关", "gateway", self._config.network.gateway_ip, ports=(80,)),
            LanHostTarget(
                "rdk_s100",
                "RDK S100 主控",
                "master",
                self._config.network.rdk_ip,
                ports=(self._config.network.ws_port, self._config.network.web_port, 8090, 8091),
            ),
            LanHostTarget("rdk_x5", "RDK X5 视觉/辅控", "edge", x5_ip, ports=(22, 8089)),
            LanHostTarget("vbot", "Vbot 机器狗", "dog", self._config.dog.host, ports=(22,)),
        ]

        seen_car_ids: set[str] = set()
        cfg_cars = self._ocean_cfg.get("cars") or {}
        mac_to_cfg = {
            str(entry.get("car_id") or "").upper(): (mac.lower(), entry)
            for mac, entry in cfg_cars.items()
            if isinstance(entry, dict) and entry.get("car_id")
        }

        for cid, car_def in self._config.cars.items():
            seen_car_ids.add(cid)
            live = cars_state.get(cid) or {}
            cfg_mac, cfg_entry = mac_to_cfg.get(cid, ("", {}))
            mac = str(live.get("mac") or car_def.mac or cfg_mac).lower()
            ip = str(live.get("ip") or ip_by_mac.get(mac, "")).strip()
            name = str(live.get("display_name") or cfg_entry.get("display_name") or cid)
            targets.append(LanHostTarget(f"car_{cid}", f"{cid} · {name}", "car", ip=ip, mac=mac))

        for cid, (mac, entry) in mac_to_cfg.items():
            if cid in seen_car_ids or entry.get("enabled") is False:
                continue
            ip = ip_by_mac.get(mac, "")
            name = str(entry.get("display_name") or cid)
            targets.append(LanHostTarget(f"car_{cid}", f"{cid} · {name}", "car", ip=ip, mac=mac))

        return targets

    async def _run_loop(self) -> None:
        while True:
            try:
                await self.refresh_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("LAN monitor probe error: %s", exc)
            await asyncio.sleep(self._interval_s)


@dataclass
class CameraSourceInfo:
    source_id: str
    label: str
    kind: str  # "engine" | "http_proxy" | "v4l2"
    url_or_dev: str
    available: bool = True
    detail: str = ""
    res: list[int] | None = None


class CameraHub:
    """Unified multi-camera feed manager (GameEngine frame, S100/X5 HTTP proxies, free V4L2 nodes)."""

    def __init__(
        self,
        frame_provider: Callable[[bool], tuple[bytes | None, dict[str, Any]]] | None = None,
        edge_nodes_provider: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self._frame_provider = frame_provider
        self._edge_nodes_provider = edge_nodes_provider
        self._v4l2_readers: dict[str, V4L2Reader] = {}
        self._sources_cache: list[CameraSourceInfo] = []
        self._sources_ts: float = 0.0

    def _probe_http_ok_sync(self, url: str) -> bool:
        try:
            with urllib.request.urlopen(url, timeout=0.4) as resp:
                return getattr(resp, "status", 200) == 200
        except Exception:
            return False

    def _fetch_http_bytes_sync(self, url: str) -> bytes | None:
        try:
            with urllib.request.urlopen(url, timeout=2.5) as resp:
                if getattr(resp, "status", 200) != 200:
                    return None
                return resp.read()
        except Exception:
            return None

    async def discover_sources(self, force: bool = False) -> list[CameraSourceInfo]:
        now = time.monotonic()
        if not force and self._sources_cache and now - self._sources_ts < 5.0:
            return self._sources_cache

        sources: list[CameraSourceInfo] = []
        if self._frame_provider is not None:
            _, meta = self._frame_provider(False)
            sources.append(
                CameraSourceInfo(
                    source_id="engine",
                    label="主控视觉流 (ocean-board)",
                    kind="engine",
                    url_or_dev=str(meta.get("backend") or "auto"),
                    available=bool(meta.get("has_frame")),
                    detail="实时叠加 ArUco 标定与垃圾检测" if meta.get("has_frame") else "等待相机帧",
                    res=meta.get("res"),
                )
            )

        # Detect local arm-station HTTP camera proxy (:8090) so we never fight for /dev/video* locks.
        arm_proxy_candidates = [
            ("arm_top", "S100 顶部相机 (Deli 1080P · :8090)", "http://127.0.0.1:8090/cam/0.jpg"),
            ("arm_wrist", "S100 腕部相机 (Gemini 335 · :8090)", "http://127.0.0.1:8090/cam/1.jpg"),
        ]
        proxy_checks = await asyncio.gather(
            *(asyncio.to_thread(self._probe_http_ok_sync, url) for _, _, url in arm_proxy_candidates)
        )
        proxy_active_top = proxy_checks[0]
        proxy_active_wrist = proxy_checks[1]
        for (sid, label, url), ok in zip(arm_proxy_candidates, proxy_checks):
            if ok:
                sources.append(
                    CameraSourceInfo(
                        source_id=sid,
                        label=label,
                        kind="http_proxy",
                        url_or_dev=url,
                        available=True,
                        detail="来自 S100 :8090 无冲突代理流",
                    )
                )

        # Also list local S100 V4L2 color nodes (skip devices already served via active :8090 proxy)
        v4l2_nodes = await asyncio.to_thread(discover_v4l2_color_devices)
        for item in v4l2_nodes:
            dev, name = item["dev"], item["name"]
            if proxy_active_top and "Deli" in name:
                continue
            if proxy_active_wrist and "Gemini" in name:
                continue
            sid = f"v4l2_{item['id']}"
            sources.append(
                CameraSourceInfo(
                    source_id=sid,
                    label=f"S100 · {name} ({dev})",
                    kind="v4l2",
                    url_or_dev=dev,
                    available=True,
                    detail="S100 V4L2 本地彩色节点",
                )
            )

        # Include remote edge-node cameras (e.g. RDK X5 192.168.1.192:8089)
        if self._edge_nodes_provider is not None:
            for node_id, node in (self._edge_nodes_provider() or {}).items():
                if not node.get("agent_online"):
                    continue
                node_ip = node.get("ip", "")
                node_label = node.get("label") or node_id
                for cam in node.get("cameras") or []:
                    cam_id = cam.get("id") or ""
                    if not cam_id:
                        continue
                    sources.append(
                        CameraSourceInfo(
                            source_id=f"{node_id}_{cam_id}",
                            label=f"{node_label} · {cam.get('name', cam_id)} ({cam.get('dev', cam_id)})",
                            kind="http_proxy",
                            url_or_dev=f"http://{node_ip}:8089/api/camera/snapshot?source={cam_id}",
                            available=True,
                            detail=f"来自 {node_ip}:8089 实时代理",
                            res=cam.get("res"),
                        )
                    )

        self._sources_cache = sources
        self._sources_ts = now
        for reader in self._v4l2_readers.values():
            reader.release_if_idle()
        return sources

    async def get_snapshot(self, source_id: str = "", overlay: bool = False) -> tuple[bytes | None, str]:
        sources = await self.discover_sources()
        if not source_id:
            # Prefer live engine frame if available, else first active http_proxy, else first source
            chosen = next((s for s in sources if s.source_id == "engine" and s.available), None)
            if chosen is None:
                chosen = next((s for s in sources if s.kind == "http_proxy" and s.available), None)
            if chosen is None and sources:
                chosen = sources[0]
        else:
            chosen = next((s for s in sources if s.source_id == source_id), None)

        if chosen is None:
            return None, f"未找到摄像头源: {source_id or 'default'}"

        if chosen.kind == "engine" and self._frame_provider is not None:
            jpg, meta = self._frame_provider(overlay)
            if jpg is None:
                return None, str(meta.get("detail") or "主控视觉尚未采集到有效图像帧")
            return jpg, ""

        if chosen.kind == "http_proxy":
            jpg = await asyncio.to_thread(self._fetch_http_bytes_sync, chosen.url_or_dev)
            if jpg is None:
                return None, f"代理流不可用: {chosen.url_or_dev}"
            return jpg, ""

        if chosen.kind == "v4l2":
            reader = self._v4l2_readers.setdefault(chosen.url_or_dev, V4L2Reader(chosen.url_or_dev))
            jpg, _, err = await reader.capture_jpeg()
            return jpg, err

        return None, "不支持的摄像头类型"

    def close(self) -> None:
        for reader in self._v4l2_readers.values():
            reader.release()
        self._v4l2_readers.clear()


class MonitorService:
    """Combines live swarm state, LAN diagnostics, and multi-camera feeds."""

    def __init__(
        self,
        config: AppConfig,
        state_provider: Callable[[str | None], dict[str, Any]],
        *,
        apps_provider: Callable[[], list[dict[str, Any]]] | None = None,
        vision_provider: Callable[[], dict[str, Any]] | None = None,
        frame_provider: Callable[[bool], tuple[bytes | None, dict[str, Any]]] | None = None,
        ocean_cfg: dict[str, Any] | None = None,
    ) -> None:
        self._config = config
        self._state_provider = state_provider
        self._apps_provider = apps_provider
        self._vision_provider = vision_provider
        self._ocean_cfg = ocean_cfg if ocean_cfg is not None else load_ocean_config_json()
        self.lan = LanMonitor(config, ocean_cfg=self._ocean_cfg, state_provider=state_provider)
        self.cameras = CameraHub(
            frame_provider=frame_provider,
            edge_nodes_provider=lambda: self.lan.snapshot().get("edge_nodes") or {},
        )
        self._hub_connected_provider: Callable[[], bool] | None = None

    def set_hub_connected_provider(self, fn: Callable[[], bool]) -> None:
        self._hub_connected_provider = fn

    async def start(self) -> None:
        await self.lan.start()

    async def stop(self) -> None:
        await self.lan.stop()
        self.cameras.close()

    async def build_monitor_payload(self) -> dict[str, Any]:
        arena = self._state_provider(None)
        lan_snap = self.lan.snapshot()
        ip_by_mac = lan_snap.get("ip_by_mac") or {}
        hosts_by_id = {h["id"]: h for h in lan_snap.get("hosts") or []}
        sources = await self.cameras.discover_sources()

        cars_out: dict[str, Any] = {}
        cfg_cars = self._ocean_cfg.get("cars") or {}
        mac_to_cfg = {
            str(entry.get("car_id") or "").upper(): (mac.lower(), entry)
            for mac, entry in cfg_cars.items()
            if isinstance(entry, dict) and entry.get("car_id")
        }

        for cid, car_info in (arena.get("cars") or {}).items():
            row = dict(car_info)
            cfg_mac, cfg_entry = mac_to_cfg.get(cid, ("", {}))
            mac = str(row.get("mac") or cfg_mac).lower()
            host_entry = hosts_by_id.get(f"car_{cid}", {})
            row["mac"] = mac
            row["chassis_mac"] = str(cfg_entry.get("chassis_mac") or "")
            row["ip"] = str(row.get("ip") or host_entry.get("ip") or ip_by_mac.get(mac, ""))
            row["ping_ok"] = host_entry.get("reachable", False)
            row["rtt_ms"] = host_entry.get("rtt_ms")
            cars_out[cid] = row

        # Include spare/extra cars from ocean-config.json (e.g. A5) if not in active arena slots
        for cid, (mac, entry) in mac_to_cfg.items():
            if cid in cars_out or entry.get("enabled") is False:
                continue
            host_entry = hosts_by_id.get(f"car_{cid}", {})
            cars_out[cid] = {
                "display_name": entry.get("display_name") or cid,
                "role": entry.get("role") or "spare",
                "marker_id": entry.get("marker_id"),
                "online": False,
                "mac": mac,
                "chassis_mac": entry.get("chassis_mac") or "",
                "ip": host_entry.get("ip") or ip_by_mac.get(mac, ""),
                "ping_ok": host_entry.get("reachable", False),
                "rtt_ms": host_entry.get("rtt_ms"),
                "battery_pct": None,
                "rssi": None,
                "spare": True,
                "pose": {"x": 0.0, "y": 0.0, "yaw_deg": 0.0, "visible": False},
            }

        dog = dict(arena.get("dog") or {})
        dog_host = hosts_by_id.get("vbot", {})
        dog.setdefault("host", self._config.dog.host)
        dog["ping_ok"] = dog_host.get("reachable", False)
        dog["rtt_ms"] = dog_host.get("rtt_ms")

        apps = self._apps_provider() if self._apps_provider else []
        vision = self._vision_provider() if self._vision_provider else {
            "backend": self._config.camera.backend,
            "calibrated": False,
            "has_frame": False,
            "trash_count": arena.get("trash_count", 0),
        }

        try:
            ctrl_ver = importlib.metadata.version("ocean-board")
        except Exception:
            ctrl_ver = "0.1.0"

        return {
            "ts": round(time.time(), 3),
            "controller_version": ctrl_ver,
            "hub_connected": self._hub_connected_provider() if self._hub_connected_provider else True,
            "match": {
                "state": arena.get("match_state", "idle"),
                "elapsed_s": arena.get("elapsed_s", 0.0),
                "remaining_s": arena.get("remaining_s", 0.0),
                "scores": arena.get("scores", {}),
                "arm_busy": arena.get("arm_busy", False),
                "last_error": arena.get("last_error", ""),
            },
            "cars": cars_out,
            "arms": arena.get("arms", {}),
            "dog": dog,
            "apps": apps,
            "vision": vision,
            "edge_nodes": lan_snap.get("edge_nodes") or {},
            "lan": lan_snap,
            "cameras": [
                {
                    "id": s.source_id,
                    "label": s.label,
                    "kind": s.kind,
                    "available": s.available,
                    "detail": s.detail,
                    "res": s.res,
                }
                for s in sources
            ],
        }
