from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import signal
import sys
import time
import urllib.request
from typing import Any

import websockets

from ocean_board.config import AppConfig, load_config
from ocean_board.openwrt_config import sync_config_from_openwrt
from ocean_board.web.dashboard import DashboardServer
from ocean_board.web.monitor import MonitorService

logger = logging.getLogger(__name__)


class HubStateMirror:
    """Passively mirrors live `arena_state` from a running ocean-board Hub."""

    def __init__(self, ws_url: str, http_state_url: str, config: AppConfig) -> None:
        self._ws_url = ws_url
        self._http_state_url = http_state_url
        self._config = config
        self._latest_state: dict[str, Any] = self._empty_state()
        self._ws_connected = False
        self._last_rx_ts = 0.0
        self._task: asyncio.Task[None] | None = None

    def _empty_state(self) -> dict[str, Any]:
        return {
            "type": "arena_state",
            "match_state": "idle",
            "elapsed_s": 0.0,
            "remaining_s": self._config.game.duration_s,
            "scores": {"A": 0, "B": 0, "C": 0, "total": 0},
            "cars": {
                cid: {
                    "display_name": c.display_name or cid,
                    "role": c.role,
                    "marker_id": c.marker_id,
                    "online": False,
                    "mac": c.mac,
                    "pose": {"x": c.spawn[0], "y": c.spawn[1], "yaw_deg": 0.0, "visible": False},
                }
                for cid, c in self._config.cars.items()
            },
            "arms": {aid: {"online": False, "state": "offline"} for aid in self._config.arms.endpoints},
            "dog": {"online": False, "dog_id": "vbot", "loco_action": "", "last_event": ""},
            "trash_count": 0,
        }

    def connected(self) -> bool:
        return self._ws_connected or (time.monotonic() - self._last_rx_ts < 4.0)

    def get_state(self, _bound_car: str | None = None) -> dict[str, Any]:
        return self._latest_state

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    def _fetch_http_state_sync(self) -> dict[str, Any] | None:
        try:
            with urllib.request.urlopen(self._http_state_url, timeout=1.0) as resp:
                if getattr(resp, "status", 200) != 200:
                    return None
                data = json.loads(resp.read().decode("utf-8"))
                return data if isinstance(data, dict) else None
        except Exception:
            return None

    async def _run_loop(self) -> None:
        while True:
            # Seed immediately from HTTP /api/state if available
            http_data = await asyncio.to_thread(self._fetch_http_state_sync)
            if http_data is not None:
                self._latest_state = http_data
                self._last_rx_ts = time.monotonic()

            try:
                async with websockets.connect(self._ws_url, open_timeout=3, ping_interval=5) as ws:
                    self._ws_connected = True
                    logger.info("Connected to Hub WS mirror at %s", self._ws_url)
                    async for raw in ws:
                        if not isinstance(raw, str):
                            continue
                        try:
                            msg = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        if msg.get("type") == "arena_state":
                            self._latest_state = msg
                            self._last_rx_ts = time.monotonic()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._ws_connected = False
                logger.debug("Hub WS mirror reconnect pending (%s)", exc)
            await asyncio.sleep(1.5)


async def run_monitor_sidecar(
    config_path: str | None,
    port: int,
    hub_host: str,
) -> None:
    cfg = load_config(config_path)
    sync_config_from_openwrt(cfg)
    ws_url = f"ws://{hub_host}:{cfg.network.ws_port}/ws/app"
    http_state_url = f"http://{hub_host}:{cfg.network.web_port}/api/state"

    mirror = HubStateMirror(ws_url, http_state_url, cfg)
    monitor = MonitorService(cfg, mirror.get_state)
    monitor.set_hub_connected_provider(mirror.connected)

    server = DashboardServer(
        cfg,
        mirror.get_state,
        monitor_service=monitor,
        default_page="monitor",
        listen_port=port,
    )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)

    await mirror.start()
    await server.start()
    try:
        await stop_event.wait()
    finally:
        await server.stop()
        await mirror.stop()


def cli() -> None:
    parser = argparse.ArgumentParser(description="Ocean Clean Swarm RDK S100 Ops Control Center")
    parser.add_argument("--config", type=str, default=None, help="Path to arena.yaml")
    parser.add_argument("--port", type=int, default=8088, help="HTTP listen port (default: 8088)")
    parser.add_argument("--hub-host", type=str, default="127.0.0.1", help="Hub host for WS/HTTP state")
    parser.add_argument("--log-level", default="INFO", help="Logging level")
    args = parser.parse_args()

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    try:
        asyncio.run(run_monitor_sidecar(args.config, args.port, args.hub_host))
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    cli()
