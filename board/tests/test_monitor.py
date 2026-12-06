from __future__ import annotations

import asyncio
import json

from ocean_board.config import load_config
from ocean_board.edge_agent import EdgeAgentServer
from ocean_board.game.engine import GameEngine
from ocean_board.hub.arm_bridge import ArmBridge
from ocean_board.hub.dog_bridge import DogBridge
from ocean_board.hub.fleet_manager import FleetManager
from ocean_board.vision.camera import MockArenaBackend
from ocean_board.web.dashboard import DashboardServer
from ocean_board.web.monitor import MonitorService, parse_ip_neigh, parse_ping_rtt_ms


def test_parse_ip_neigh_and_ping() -> None:
    sample_neigh = """
192.168.1.1 dev wlan0 lladdr 94:83:c4:7f:fe:45 REACHABLE
192.168.1.188 dev wlan0 lladdr CC:68:C7:A1:24:40 STALE
192.168.1.116 dev wlan0 FAILED
fe80::1 dev wlan0 lladdr 94:83:c4:7f:fe:45 router STALE
"""
    parsed = parse_ip_neigh(sample_neigh)
    assert parsed == [
        {"ip": "192.168.1.1", "dev": "wlan0", "mac": "94:83:c4:7f:fe:45", "state": "REACHABLE"},
        {"ip": "192.168.1.188", "dev": "wlan0", "mac": "cc:68:c7:a1:24:40", "state": "STALE"},
        {"ip": "192.168.1.116", "dev": "wlan0", "mac": "", "state": "FAILED"},
    ]
    assert parse_ping_rtt_ms("64 bytes from 192.168.1.1: icmp_seq=1 ttl=64 time=3.42 ms") == 3.42
    assert parse_ping_rtt_ms("Reply from 192.168.1.1: bytes=32 time<1ms TTL=64") == 1.0
    assert parse_ping_rtt_ms("Request timed out.") is None


async def _http_request(host: str, port: int, path: str, read_limit: int = 262144) -> tuple[bytes, bytes]:
    reader, writer = await asyncio.open_connection(host, port)
    try:
        writer.write(f"GET {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode("ascii"))
        await writer.drain()
        raw = b""
        while len(raw) < read_limit:
            chunk = await asyncio.wait_for(reader.read(4096), timeout=3.0)
            if not chunk:
                break
            raw += chunk
            if b"\r\n\r\n" in raw and ("/api/camera/stream" in path) and raw.count(b"--frame") >= 2:
                break
        hdr, _, body = raw.partition(b"\r\n\r\n")
        return hdr, body
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass


async def test_monitor_endpoints_and_camera_stream(monkeypatch) -> None:
    cfg = load_config()
    cfg.network.ws_host = "127.0.0.1"
    cfg.network.web_port = 18088

    cam = MockArenaBackend(cfg.camera)
    cam.start()
    fleet = FleetManager(cfg)
    arm_bridge = ArmBridge(cfg)
    dog_bridge = DogBridge(cfg)
    engine = GameEngine(cfg, cam, fleet, arm_bridge, dog_bridge=dog_bridge)

    # Seed one frame directly via engine internals as engine.run() would do
    pkt = cam.read()
    engine._latest_frame_bgr = pkt.color_bgr
    engine._latest_frame_ts = pkt.timestamp
    engine._latest_backend = pkt.backend
    engine._frame_fps = 15.0

    # Avoid real subprocess network latency during unit test
    async def fake_refresh(self):
        self._snapshot = {
            "ts": 123.0,
            "wifi_ssid": "OpenNet-2.4G",
            "system": {"hostname": "test-s100", "load_1m": 0.42, "mem_pct": 33.1},
            "hosts": [
                {
                    "id": "gateway",
                    "label": "OpenWrt 网关",
                    "role": "gateway",
                    "ip": "192.168.1.1",
                    "mac": "94:83:c4:7f:fe:45",
                    "reachable": True,
                    "rtt_ms": 1.2,
                    "arp_state": "REACHABLE",
                    "ports": {"80": True},
                }
            ],
            "neighbors": [{"ip": "192.168.1.1", "dev": "wlan0", "mac": "94:83:c4:7f:fe:45", "state": "REACHABLE"}],
            "listening_ports": [{"port": 8080, "addr": "0.0.0.0:8080"}],
            "ip_by_mac": {},
            "edge_nodes": {
                "rdk_x5": {
                    "id": "rdk_x5",
                    "label": "RDK X5",
                    "ip": "192.168.1.192",
                    "ping_ok": True,
                    "rtt_ms": 8.4,
                    "ports": {"22": True, "8089": True},
                    "agent_online": True,
                    "system": {"hostname": "rdk-x5", "load_1m": 0.25, "mem_pct": 28.0},
                    "cameras": [
                        {"id": "video4", "dev": "/dev/video4", "name": "RealSense D435i", "res": [1280, 720]}
                    ],
                }
            },
        }
        return self._snapshot

    monitor = MonitorService(
        cfg,
        engine.build_arena_state,
        apps_provider=lambda: [{"client_name": "phone-1", "bound_car_id": "A1", "is_admin": False, "remote_ip": "192.168.1.50"}],
        vision_provider=engine.vision_snapshot,
        frame_provider=engine.latest_frame_jpeg,
    )
    monkeypatch.setattr(monitor.lan, "refresh_once", lambda: fake_refresh(monitor.lan))
    await monitor.lan.refresh_once()

    dashboard = DashboardServer(
        cfg,
        engine.build_arena_state,
        monitor_service=monitor,
        default_page="monitor",
        listen_port=18088,
    )
    await dashboard.start()
    try:
        class _DummyWs:
            async def send(self, _msg: str) -> None:
                return None

        await fleet.on_car_telemetry(
            _DummyWs(),
            {
                "type": "telemetry",
                "version": "2.0.0",
                "board": "esp-sparkbot",
                "car_id": "A1",
                "mac": "11:22:33:44:55:66",
                "ip": "192.168.1.101",
                "battery_pct": 85,
                "charging": False,
                "chassis_online": True,
                "light_mode": 2,
                "motor_cfg": 2,
                "uptime_s": 42,
            },
        )
        await arm_bridge.handle_arm_message(
            _DummyWs(),
            {"type": "arm_register", "arms": ["piper_x"], "version": "1.2.0"},
        )

        hdr, body = await _http_request("127.0.0.1", 18088, "/")
        assert b"200 OK" in hdr
        assert "蓝色循环 · RDK S100 实时中控面板".encode("utf-8") in body
        assert "固件 / 板型".encode("utf-8") in body
        assert "版本 / 电量".encode("utf-8") in body

        hdr, body = await _http_request("127.0.0.1", 18088, "/api/monitor")
        assert b"200 OK" in hdr
        payload = json.loads(body.decode("utf-8"))
        assert payload["controller_version"]
        assert "A1" in payload["cars"]
        assert payload["cars"]["A1"]["version"] == "2.0.0"
        assert payload["cars"]["A1"]["chassis_online"] is True
        assert payload["cars"]["A1"]["light_mode"] == 2
        assert payload["arms"]["piper_x"]["version"] == "1.2.0"
        assert payload["apps"][0]["bound_car_id"] == "A1"
        assert payload["vision"]["backend"] == "mock"
        assert payload["lan"]["hosts"][0]["rtt_ms"] == 1.2
        assert payload["edge_nodes"]["rdk_x5"]["agent_online"] is True
        assert any(c["id"] == "engine" and c["available"] for c in payload["cameras"])
        assert any(c["id"] == "rdk_x5_video4" and c["available"] for c in payload["cameras"])

        hdr, jpg = await _http_request("127.0.0.1", 18088, "/api/camera/snapshot?source=engine&overlay=1")
        assert b"200 OK" in hdr
        assert jpg.startswith(b"\xff\xd8")

        hdr, err_body = await _http_request("127.0.0.1", 18088, "/api/camera/snapshot?source=nonexistent")
        assert b"503 Service Unavailable" in hdr
        assert json.loads(err_body.decode("utf-8"))["ok"] is False

        hdr, stream_body = await _http_request("127.0.0.1", 18088, "/api/camera/stream?source=engine")
        assert b"multipart/x-mixed-replace; boundary=frame" in hdr
        assert b"--frame" in stream_body
        assert b"\xff\xd8" in stream_body
    finally:
        await dashboard.stop()


async def test_edge_agent_status_and_snapshot(monkeypatch) -> None:
    import cv2
    import numpy as np

    agent = EdgeAgentServer(node_name="rdk_x5", host="127.0.0.1", port=18089)
    monkeypatch.setattr(
        agent,
        "_discover",
        lambda force=False: asyncio.sleep(
            0,
            result=[{"id": "video4", "dev": "/dev/video4", "name": "RealSense D435i", "formats": ["YUYV"]}],
        ),
    )
    ok, buf = cv2.imencode(".jpg", np.zeros((32, 32, 3), dtype=np.uint8))
    assert ok
    jpg_bytes = buf.tobytes()

    async def fake_snap(source_id: str) -> tuple[bytes | None, str]:
        return (jpg_bytes, "") if source_id == "video4" else (None, "missing")

    monkeypatch.setattr(agent, "_snapshot", fake_snap)

    await agent.start()
    try:
        hdr, body = await _http_request("127.0.0.1", 18089, "/api/edge/status")
        assert b"200 OK" in hdr
        status = json.loads(body.decode("utf-8"))
        assert status["node"] == "rdk_x5"
        assert status["cameras"][0]["id"] == "video4"

        hdr, snap = await _http_request("127.0.0.1", 18089, "/api/camera/snapshot?source=video4")
        assert b"200 OK" in hdr
        assert snap.startswith(b"\xff\xd8")
    finally:
        await agent.stop()
