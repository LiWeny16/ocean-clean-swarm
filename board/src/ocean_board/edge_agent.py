from __future__ import annotations

import argparse
import asyncio
import contextlib
import glob
import json
import logging
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import cv2

logger = logging.getLogger(__name__)


def read_system_metrics() -> dict[str, Any]:
    """Collect lightweight host health metrics (Linux /proc aware, safe on Windows)."""
    hostname = socket.gethostname()
    uptime_s: float | None = None
    load_1m: float | None = None
    mem_pct: float | None = None
    mem_used_mb: int | None = None
    mem_total_mb: int | None = None
    temp_c: float | None = None

    uptime_path = Path("/proc/uptime")
    if uptime_path.is_file():
        with contextlib.suppress(Exception):
            uptime_s = round(float(uptime_path.read_text().split()[0]), 1)

    loadavg_path = Path("/proc/loadavg")
    if loadavg_path.is_file():
        with contextlib.suppress(Exception):
            load_1m = round(float(loadavg_path.read_text().split()[0]), 2)

    meminfo_path = Path("/proc/meminfo")
    if meminfo_path.is_file():
        with contextlib.suppress(Exception):
            vals: dict[str, int] = {}
            for line in meminfo_path.read_text().splitlines():
                if ":" not in line:
                    continue
                k, rest = line.split(":", 1)
                num = rest.strip().split()[0]
                if num.isdigit():
                    vals[k] = int(num)
            total_kb = vals.get("MemTotal", 0)
            avail_kb = vals.get("MemAvailable", vals.get("MemFree", 0))
            if total_kb > 0:
                used_kb = max(0, total_kb - avail_kb)
                mem_total_mb = round(total_kb / 1024)
                mem_used_mb = round(used_kb / 1024)
                mem_pct = round(used_kb * 100.0 / total_kb, 1)

    for tz in sorted(glob.glob("/sys/class/thermal/thermal_zone*/temp")):
        with contextlib.suppress(Exception):
            raw = int(Path(tz).read_text().strip())
            c = raw / 1000.0 if raw > 1000 else float(raw)
            if 0.0 < c < 120.0:
                temp_c = round(c, 1)
                break

    disk_pct: float | None = None
    with contextlib.suppress(Exception):
        usage = shutil.disk_usage("/")
        disk_pct = round(usage.used * 100.0 / usage.total, 1) if usage.total else None

    return {
        "hostname": hostname,
        "platform": platform.system(),
        "uptime_s": uptime_s,
        "load_1m": load_1m,
        "mem_pct": mem_pct,
        "mem_used_mb": mem_used_mb,
        "mem_total_mb": mem_total_mb,
        "disk_pct": disk_pct,
        "temp_c": temp_c,
    }


def discover_v4l2_color_devices() -> list[dict[str, Any]]:
    """Discover local Linux V4L2 color camera nodes (MJPG/YUYV)."""
    if platform.system().lower().startswith("win"):
        return []
    found: list[dict[str, Any]] = []
    for sys_node in sorted(glob.glob("/sys/class/video4linux/video*")):
        vname = os.path.basename(sys_node)
        dev = "/dev/" + vname
        name = vname
        with contextlib.suppress(Exception):
            raw_name = Path(sys_node, "name").read_text(encoding="utf-8", errors="ignore").strip()
            if raw_name:
                name = raw_name
        try:
            fmt_out = subprocess.run(
                ["v4l2-ctl", "-d", dev, "--list-formats"],
                capture_output=True,
                text=True,
                timeout=0.8,
            ).stdout
        except Exception:
            fmt_out = ""
        formats = [fmt for fmt in ("MJPG", "YUYV") if fmt in fmt_out]
        if formats:
            found.append({"id": vname, "dev": dev, "name": name, "formats": formats})
    return found


class V4L2Reader:
    """Lazy on-demand V4L2 JPEG encoder that releases the device when idle."""

    def __init__(self, dev: str, prefer_mjpg: bool = True) -> None:
        self._dev = dev
        self._prefer_mjpg = prefer_mjpg
        self._cap: cv2.VideoCapture | None = None
        self._last_access = 0.0
        self._last_jpeg: bytes | None = None
        self._last_res: list[int] | None = None
        self._last_error: str = ""
        self._lock = asyncio.Lock()

    def _read_sync(self) -> tuple[bytes | None, list[int] | None, str]:
        try:
            if self._cap is None or not self._cap.isOpened():
                cap = cv2.VideoCapture(self._dev, cv2.CAP_V4L2)
                if not cap.isOpened():
                    cap.release()
                    return None, None, f"无法打开 {self._dev}（可能已被占用）"
                if self._prefer_mjpg:
                    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
                cap.set(cv2.CAP_PROP_FPS, 30)
                self._cap = cap
                for _ in range(2):
                    self._cap.read()
            ok, frame = self._cap.read()
            if not ok or frame is None:
                self.release()
                return None, None, f"{self._dev} 读取帧失败"
            if frame.ndim == 2:
                frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
            elif frame.ndim == 3 and frame.shape[2] == 4:
                frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
            h, w = frame.shape[:2]
            ok_enc, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 82])
            if not ok_enc:
                return None, None, "JPEG 编码失败"
            return buf.tobytes(), [w, h], ""
        except Exception as exc:
            self.release()
            return None, None, str(exc)

    async def capture_jpeg(self) -> tuple[bytes | None, list[int] | None, str]:
        async with self._lock:
            now = time.monotonic()
            if self._last_jpeg is not None and now - self._last_access < 0.06:
                return self._last_jpeg, self._last_res, self._last_error
            jpeg, res, err = await asyncio.to_thread(self._read_sync)
            self._last_access = now
            self._last_jpeg = jpeg
            self._last_res = res
            self._last_error = err
            return jpeg, res, err

    def release_if_idle(self, idle_s: float = 5.0) -> None:
        if self._cap is not None and time.monotonic() - self._last_access > idle_s:
            self.release()

    def release(self) -> None:
        if self._cap is not None:
            with contextlib.suppress(Exception):
                self._cap.release()
            self._cap = None


class EdgeAgentServer:
    """Lightweight HTTP camera & health agent for edge RDK boards (e.g. RDK X5)."""

    def __init__(self, node_name: str = "rdk_x5", host: str = "0.0.0.0", port: int = 8089) -> None:
        self._node_name = node_name
        self._host = host
        self._port = port
        self._readers: dict[str, V4L2Reader] = {}
        self._devices_cache: list[dict[str, Any]] = []
        self._devices_ts: float = 0.0
        self._server: asyncio.AbstractServer | None = None
        self._reaper_task: asyncio.Task[None] | None = None

    async def _discover(self, force: bool = False) -> list[dict[str, Any]]:
        now = time.monotonic()
        if not force and self._devices_cache and now - self._devices_ts < 5.0:
            return self._devices_cache
        self._devices_cache = await asyncio.to_thread(discover_v4l2_color_devices)
        self._devices_ts = now
        return self._devices_cache

    async def _snapshot(self, source_id: str) -> tuple[bytes | None, str]:
        devices = await self._discover()
        chosen = next((d for d in devices if d["id"] == source_id or d["dev"] == source_id), None)
        if chosen is None and not source_id and devices:
            chosen = devices[0]
        if chosen is None:
            return None, f"未找到摄像头: {source_id}"
        dev = chosen["dev"]
        prefer_mjpg = "MJPG" in (chosen.get("formats") or [])
        reader = self._readers.setdefault(dev, V4L2Reader(dev, prefer_mjpg=prefer_mjpg))
        jpg, res, err = await reader.capture_jpeg()
        if res is not None:
            chosen["res"] = res
        return jpg, err

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle_client, self._host, self._port)
        self._reaper_task = asyncio.create_task(self._idle_reaper())
        logger.info("Edge Agent (%s) listening on http://%s:%d", self._node_name, self._host, self._port)

    async def stop(self) -> None:
        if self._reaper_task is not None:
            self._reaper_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reaper_task
            self._reaper_task = None
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        for r in self._readers.values():
            r.release()
        self._readers.clear()

    async def _idle_reaper(self) -> None:
        while True:
            await asyncio.sleep(2.0)
            for r in self._readers.values():
                r.release_if_idle(5.0)

    async def _send(self, writer: asyncio.StreamWriter, body: bytes, ctype: str, status: str = "200 OK") -> None:
        hdr = (
            f"HTTP/1.1 {status}\r\n"
            f"Content-Type: {ctype}\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Cache-Control: no-store\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(hdr + body)
        await writer.drain()

    async def _stream_mjpeg(self, writer: asyncio.StreamWriter, source_id: str) -> None:
        boundary = "frame"
        writer.write(
            (
                "HTTP/1.1 200 OK\r\n"
                f"Content-Type: multipart/x-mixed-replace; boundary={boundary}\r\n"
                "Cache-Control: no-store\r\nConnection: close\r\n\r\n"
            ).encode("ascii")
        )
        await writer.drain()
        while True:
            jpg, _ = await self._snapshot(source_id)
            if jpg is not None:
                writer.write(
                    f"--{boundary}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpg)}\r\n\r\n".encode("ascii")
                    + jpg
                    + b"\r\n"
                )
                await writer.drain()
                await asyncio.sleep(0.08)
            else:
                await asyncio.sleep(0.35)

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            raw_line = await asyncio.wait_for(reader.readline(), timeout=3.0)
            if not raw_line:
                return
            parts = raw_line.decode("utf-8", errors="ignore").split()
            raw_target = parts[1] if len(parts) >= 2 else "/"
            while True:
                line = await asyncio.wait_for(reader.readline(), timeout=2.0)
                if not line or line in (b"\r\n", b"\n"):
                    break
            parsed = urlsplit(raw_target)
            path = parsed.path or "/"
            qs = parse_qs(parsed.query)
            source = (qs.get("source") or [""])[0]

            if path == "/api/camera/stream":
                await self._stream_mjpeg(writer, source)
                return
            if path == "/api/camera/snapshot":
                jpg, err = await self._snapshot(source)
                if jpg is None:
                    await self._send(
                        writer,
                        json.dumps({"ok": False, "error": err}, ensure_ascii=False).encode("utf-8"),
                        "application/json; charset=utf-8",
                        status="503 Service Unavailable",
                    )
                else:
                    await self._send(writer, jpg, "image/jpeg")
                return
            if path == "/api/camera/sources":
                cams = await self._discover(force=True)
                await self._send(
                    writer,
                    json.dumps(cams, ensure_ascii=False).encode("utf-8"),
                    "application/json; charset=utf-8",
                )
                return
            devices = await self._discover()
            sys_info = await asyncio.to_thread(read_system_metrics)
            payload = {
                "node": self._node_name,
                "ts": round(time.time(), 2),
                "system": sys_info,
                "cameras": devices,
            }
            await self._send(
                writer,
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8",
            )
        except Exception:
            pass
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()


async def _run_agent(node_name: str, host: str, port: int) -> None:
    srv = EdgeAgentServer(node_name=node_name, host=host, port=port)
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)
    await srv.start()
    try:
        await stop_event.wait()
    finally:
        await srv.stop()


def cli() -> None:
    parser = argparse.ArgumentParser(description="Ocean Clean Swarm Edge Node Agent (RDK X5)")
    parser.add_argument("--node", default="rdk_x5", help="Node identifier")
    parser.add_argument("--host", default="0.0.0.0", help="Listen host")
    parser.add_argument("--port", type=int, default=8089, help="Listen port")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    try:
        asyncio.run(_run_agent(args.node, args.host, args.port))
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    cli()
