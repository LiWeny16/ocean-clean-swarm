from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

from ocean_board.config import AppConfig
from ocean_board.web.lan_guard import is_lan_client
from ocean_board.web.monitor import MonitorService
from ocean_board.web.qr import build_play_url, generate_qr_svg

logger = logging.getLogger(__name__)


def render_dashboard_html(config: AppConfig) -> str:
    template = (Path(__file__).parent / "static" / "dashboard.html").read_text(
        encoding="utf-8"
    )
    return (
        template.replace(
            "__ARENA_JSON__",
            json.dumps(config.arena.model_dump(), ensure_ascii=False).replace(
                "<", "\\u003c"
            ),
        )
        .replace("__CAR_SIZE__", str(config.penalty.car_size_m))
        .replace(
            "__SPAWNS_JSON__",
            json.dumps({cid: c.spawn for cid, c in config.cars.items()}),
        )
        .replace("__WS_PORT__", str(config.network.ws_port))
    )


def render_monitor_html(config: AppConfig, *, standalone: bool = False) -> str:
    template = (Path(__file__).parent / "static" / "monitor.html").read_text(
        encoding="utf-8"
    )
    return (
        template.replace("__WS_PORT__", str(config.network.ws_port))
        .replace("__WEB_PORT__", str(config.network.web_port))
        .replace("__RDK_IP__", config.network.rdk_ip)
        .replace("__STANDALONE__", "true" if standalone else "false")
    )


def render_play_html(config: AppConfig) -> str:
    template = (Path(__file__).parent / "static" / "play.html").read_text(
        encoding="utf-8"
    )
    return (
        template.replace(
            "__ARENA_JSON__",
            json.dumps(config.arena.model_dump(), ensure_ascii=False).replace(
                "<", "\\u003c"
            ),
        )
        .replace("__CAR_SIZE__", str(config.penalty.car_size_m))
        .replace(
            "__SPAWNS_JSON__",
            json.dumps({cid: c.spawn for cid, c in config.cars.items()}),
        )
        .replace("__WS_PORT__", str(config.network.ws_port))
        .replace("__WEB_PORT__", str(config.network.web_port))
        .replace("__RDK_IP__", config.network.rdk_ip)
        .replace("__WIFI_SSID__", config.network.wifi_hint)
    )


class DashboardServer:
    """Lightweight asyncio HTTP server serving referee UI and S100 live Ops Control Center."""

    def __init__(
        self,
        config: AppConfig,
        state_provider: Callable[[str | None], dict[str, Any]],
        *,
        monitor_service: MonitorService | None = None,
        recording_engine: Any = None,
        default_page: str = "dashboard",
        listen_port: int | None = None,
    ) -> None:
        self._config = config
        self._state_provider = state_provider
        self._monitor = monitor_service or MonitorService(config, state_provider)
        self._recording_engine = recording_engine
        self._default_page = default_page
        self._listen_port = listen_port or config.network.web_port
        self._server: asyncio.AbstractServer | None = None

    async def start(self) -> None:
        await self._monitor.start()
        self._server = await asyncio.start_server(
            self._handle_client,
            self._config.network.ws_host,
            self._listen_port,
        )
        logger.info(
            "Web Dashboard listening on http://%s:%d (default=%s)",
            self._config.network.ws_host,
            self._listen_port,
            self._default_page,
        )

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        await self._monitor.stop()

    async def _send_response(
        self,
        writer: asyncio.StreamWriter,
        body: bytes,
        ctype: str,
        status: str = "200 OK",
        extra_headers: str = "",
    ) -> None:
        headers = (
            f"HTTP/1.1 {status}\r\n"
            f"Content-Type: {ctype}\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Cache-Control: no-store\r\n"
            f"{extra_headers}"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(headers + body)
        await writer.drain()

    async def _stream_mjpeg(
        self,
        writer: asyncio.StreamWriter,
        source_id: str,
        overlay: bool,
    ) -> None:
        boundary = "frame"
        header = (
            "HTTP/1.1 200 OK\r\n"
            f"Content-Type: multipart/x-mixed-replace; boundary={boundary}\r\n"
            "Cache-Control: no-store, no-cache, must-revalidate\r\n"
            "Pragma: no-cache\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(header)
        await writer.drain()

        while True:
            jpg, err = await self._monitor.cameras.get_snapshot(source_id, overlay=overlay)
            if jpg is not None:
                part_hdr = (
                    f"--{boundary}\r\n"
                    "Content-Type: image/jpeg\r\n"
                    f"Content-Length: {len(jpg)}\r\n\r\n"
                ).encode("ascii")
                writer.write(part_hdr + jpg + b"\r\n")
                await writer.drain()
                await asyncio.sleep(0.08)
            else:
                # Wait briefly before retrying if camera is temporarily unavailable
                await asyncio.sleep(0.35)

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            raw_line = await asyncio.wait_for(reader.readline(), timeout=3.0)
            if not raw_line:
                return
            parts = raw_line.decode("utf-8", errors="ignore").split()
            raw_target = parts[1] if len(parts) >= 2 else "/"
            headers_map: dict[str, str] = {}
            for _ in range(64):
                line = await asyncio.wait_for(reader.readline(), timeout=2.0)
                if not line or line in (b"\r\n", b"\n"):
                    break
                decoded = line.decode("utf-8", errors="ignore")
                if ":" in decoded:
                    k, v = decoded.split(":", 1)
                    key = k.strip().lower()
                    val = v.strip()
                    if key in headers_map:
                        headers_map[key] = f"{headers_map[key]}, {val}"
                    else:
                        headers_map[key] = val

            parsed = urlsplit(raw_target)
            path = parsed.path or "/"
            qs = parse_qs(parsed.query)

            if self._config.network.lan_only:
                peer = writer.get_extra_info("peername")
                peer_ip = str(peer[0]) if isinstance(peer, (tuple, list)) and peer else ""
                forwarded = [
                    headers_map[h]
                    for h in ("x-forwarded-for", "x-real-ip")
                    if h in headers_map
                ]
                if not is_lan_client(peer_ip, forwarded):
                    if path.startswith("/api/"):
                        err = json.dumps(
                            {
                                "ok": False,
                                "code": "lan_required",
                                "message": f"仅限连接场地内网 Wi-Fi ({self._config.network.wifi_hint}) 后访问",
                            },
                            ensure_ascii=False,
                        ).encode("utf-8")
                        await self._send_response(
                            writer, err, "application/json; charset=utf-8", status="403 Forbidden"
                        )
                    else:
                        deny_html = (
                            "<!doctype html><html lang='zh-CN'><meta charset='utf-8'>"
                            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                            "<title>需要连接内网</title>"
                            "<body style='font-family:system-ui,sans-serif;padding:24px;background:#eff9fc;color:#12394e'>"
                            "<h2>请先连接场地内网 Wi-Fi</h2>"
                            f"<p>本系统仅允许接入局域网 <b>{self._config.network.wifi_hint}</b> 后扫码游玩。</p>"
                            "</body></html>"
                        ).encode("utf-8")
                        await self._send_response(
                            writer, deny_html, "text/html; charset=utf-8", status="403 Forbidden"
                        )
                    return

            source = (qs.get("source") or [""])[0]
            overlay = (qs.get("overlay") or ["0"])[0] in ("1", "true", "yes")

            if path == "/api/qr.svg":
                play_url = build_play_url(
                    self._config, headers_map.get("host"), self._listen_port
                )
                svg = generate_qr_svg(play_url).encode("utf-8")
                await self._send_response(writer, svg, "image/svg+xml; charset=utf-8")
                return

            if path == "/api/play-info":
                play_url = build_play_url(
                    self._config, headers_map.get("host"), self._listen_port
                )
                body = json.dumps(
                    {
                        "play_url": play_url,
                        "wifi_ssid": self._config.network.wifi_ssid,
                        "wifi_hint": self._config.network.wifi_hint,
                        "ws_port": self._config.network.ws_port,
                        "lan_only": self._config.network.lan_only,
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
                await self._send_response(writer, body, "application/json; charset=utf-8")
                return

            if path == "/api/camera/stream":
                await self._stream_mjpeg(writer, source, overlay)
                return

            if path == "/api/camera/snapshot":
                jpg, err = await self._monitor.cameras.get_snapshot(source, overlay=overlay)
                if jpg is None:
                    err_body = json.dumps({"ok": False, "error": err}, ensure_ascii=False).encode("utf-8")
                    await self._send_response(writer, err_body, "application/json; charset=utf-8", status="503 Service Unavailable")
                else:
                    await self._send_response(writer, jpg, "image/jpeg")
                return

            if path == "/api/camera/sources":
                sources = await self._monitor.cameras.discover_sources(force=True)
                body = json.dumps(
                    [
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
                    ensure_ascii=False,
                ).encode("utf-8")
                await self._send_response(writer, body, "application/json; charset=utf-8")
                return

            if path == "/api/monitor":
                payload = await self._monitor.build_monitor_payload()
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                await self._send_response(writer, body, "application/json; charset=utf-8")
                return

            if path.startswith("/api/record/"):
                if self._recording_engine is None:
                    err = json.dumps({"ok": False, "error": "recording unavailable"}, ensure_ascii=False).encode("utf-8")
                    await self._send_response(writer, err, "application/json; charset=utf-8", status="503 Service Unavailable")
                    return
                if path == "/api/record/start":
                    res = self._recording_engine.start_recording()
                    body = json.dumps({"ok": True, **res}, ensure_ascii=False).encode("utf-8")
                    await self._send_response(writer, body, "application/json; charset=utf-8")
                    return
                if path == "/api/record/stop":
                    res = self._recording_engine.stop_recording()
                    body = json.dumps({"ok": True, **res}, ensure_ascii=False).encode("utf-8")
                    await self._send_response(writer, body, "application/json; charset=utf-8")
                    return
                if path == "/api/record/status":
                    res = self._recording_engine.recording_status()
                    body = json.dumps({"ok": True, **res}, ensure_ascii=False).encode("utf-8")
                    await self._send_response(writer, body, "application/json; charset=utf-8")
                    return
                if path == "/api/record/latest":
                    raw_bytes, fname = self._recording_engine.read_latest_recording()
                    if raw_bytes is None:
                        err = json.dumps({"ok": False, "error": "暂无录制文件"}, ensure_ascii=False).encode("utf-8")
                        await self._send_response(writer, err, "application/json; charset=utf-8", status="404 Not Found")
                    else:
                        await self._send_response(
                            writer,
                            raw_bytes,
                            "application/x-ndjson; charset=utf-8",
                            extra_headers=f'Content-Disposition: attachment; filename="{fname}"\r\n',
                        )
                    return

            if path.startswith("/api/state"):
                body = json.dumps(
                    self._state_provider(None), ensure_ascii=False
                ).encode("utf-8")
                await self._send_response(writer, body, "application/json; charset=utf-8")
                return

            if path == "/static/maps/blue_cycle_preview.png":
                body = (
                    Path(__file__).parent / "static/maps/blue_cycle_preview.png"
                ).read_bytes()
                await self._send_response(writer, body, "image/png")
                return

            if path in ("/play", "/rc"):
                body = render_play_html(self._config).encode("utf-8")
                await self._send_response(writer, body, "text/html; charset=utf-8")
                return

            if path in ("/monitor", "/ops") or (path == "/" and self._default_page == "monitor"):
                body = render_monitor_html(
                    self._config, standalone=(self._default_page == "monitor")
                ).encode("utf-8")
                await self._send_response(writer, body, "text/html; charset=utf-8")
                return

            body = render_dashboard_html(self._config).encode("utf-8")
            await self._send_response(writer, body, "text/html; charset=utf-8")
        except Exception:
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
