from __future__ import annotations

import asyncio
import json

import cv2
import numpy as np
import websockets
from websockets.exceptions import ConnectionClosed

from ocean_board.config import load_config
from ocean_board.game.engine import GameEngine
from ocean_board.hub.arm_bridge import ArmBridge
from ocean_board.hub.dog_bridge import DogBridge
from ocean_board.hub.fleet_manager import FleetManager
from ocean_board.hub.ws_server import HubWsServer
from ocean_board.vision.camera import MockArenaBackend
from ocean_board.web.dashboard import DashboardServer
from ocean_board.web.lan_guard import is_lan_client, is_lan_ip
from ocean_board.web.qr import build_play_url, generate_qr_svg


def test_lan_ip_and_forwarded_guard() -> None:
    assert is_lan_ip("127.0.0.1")
    assert is_lan_ip("::1")
    assert is_lan_ip("192.168.1.117")
    assert is_lan_ip("10.0.0.5")
    assert is_lan_ip("172.16.12.34")
    assert is_lan_ip("::ffff:192.168.1.88")
    assert not is_lan_ip("8.8.8.8")
    assert not is_lan_ip("1.1.1.1")
    assert not is_lan_ip("")

    assert is_lan_client("192.168.1.50")
    assert is_lan_client("192.168.1.50", ["192.168.1.1"])
    assert not is_lan_client("8.8.8.8")
    assert not is_lan_client("192.168.1.50", ["8.8.8.8, 192.168.1.1"])


def test_qr_svg_decodes_to_lan_play_url() -> None:
    cfg = load_config()
    cfg.network.rdk_ip = "192.168.1.117"
    cfg.network.web_port = 8080

    # Loopback host falls back to configured LAN rdk_ip so phones scanning big screen can reach it.
    assert build_play_url(cfg, "127.0.0.1:8080", 8080) == "http://192.168.1.117:8080/play"
    assert build_play_url(cfg, "localhost:8080", 8080) == "http://192.168.1.117:8080/play"
    assert build_play_url(cfg, "192.168.1.120:8080", 8080) == "http://192.168.1.120:8080/play"

    url = build_play_url(cfg, "192.168.1.117:8080", 8080)
    svg = generate_qr_svg(url)
    assert "<svg " in svg

    # Verify with OpenCV's encoder + detector roundtrip
    mat = cv2.QRCodeEncoder_create().encode(url)
    img = cv2.resize(np.pad(mat, 4, constant_values=255), (256, 256), interpolation=cv2.INTER_NEAREST)
    decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(img)
    assert decoded == url


async def _raw_http(
    host: str,
    port: int,
    path: str,
    headers: dict[str, str] | None = None,
) -> tuple[bytes, bytes]:
    reader, writer = await asyncio.open_connection(host, port)
    try:
        hdr_lines = [f"GET {path} HTTP/1.1", f"Host: {host}:{port}", "Connection: close"]
        for k, v in (headers or {}).items():
            hdr_lines.append(f"{k}: {v}")
        writer.write(("\r\n".join(hdr_lines) + "\r\n\r\n").encode("ascii"))
        await writer.drain()
        raw = b""
        while True:
            chunk = await asyncio.wait_for(reader.read(8192), timeout=3.0)
            if not chunk:
                break
            raw += chunk
        hdr, _, body = raw.partition(b"\r\n\r\n")
        return hdr, body
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass


async def test_web_player_routes_qr_and_lan_only_guard() -> None:
    cfg = load_config()
    cfg.network.ws_host = "127.0.0.1"
    cfg.network.ws_port = 18769
    cfg.network.udp_discover_port = 18770
    cfg.network.web_port = 18089
    cfg.network.lan_only = True

    cam = MockArenaBackend(cfg.camera)
    cam.start()
    fleet = FleetManager(cfg)
    arm_bridge = ArmBridge(cfg)
    dog_bridge = DogBridge(cfg)
    engine = GameEngine(cfg, cam, fleet, arm_bridge, dog_bridge=dog_bridge)
    hub = HubWsServer(
        cfg,
        fleet,
        arm_bridge,
        dog_bridge=dog_bridge,
        state_provider=engine.build_arena_state,
        match_command_handler=engine.handle_match_command,
    )
    dashboard = DashboardServer(cfg, engine.build_arena_state, listen_port=18089)
    await hub.start()
    await dashboard.start()

    try:
        # 1. /play & /rc return rendered player UI with no unresolved template tokens
        for route in ("/play", "/rc"):
            hdr, body = await _raw_http("127.0.0.1", 18089, route)
            assert b"200 OK" in hdr
            text = body.decode("utf-8")
            assert "蓝色循环 · 地瓜号海港" in text
            assert "__ARENA_JSON__" not in text
            assert "__WS_PORT__" not in text
            assert "18769" in text

        # 2. /api/qr.svg & /api/play-info
        hdr, svg_bytes = await _raw_http("127.0.0.1", 18089, "/api/qr.svg")
        assert b"200 OK" in hdr
        assert b"image/svg+xml" in hdr
        assert b"<svg " in svg_bytes

        hdr, info_bytes = await _raw_http("127.0.0.1", 18089, "/api/play-info")
        assert b"200 OK" in hdr
        info = json.loads(info_bytes.decode("utf-8"))
        assert info["play_url"] == "http://192.168.1.117:18089/play"
        assert info["ws_port"] == 18769
        assert info["lan_only"] is True

        # 3. Non-LAN forwarded requests are blocked with 403 on HTTP and 1008 on WS
        hdr, deny_html = await _raw_http(
            "127.0.0.1", 18089, "/play", headers={"X-Forwarded-For": "8.8.8.8"}
        )
        assert b"403 Forbidden" in hdr
        assert "内网".encode("utf-8") in deny_html

        hdr, deny_json = await _raw_http(
            "127.0.0.1", 18089, "/api/play-info", headers={"X-Forwarded-For": "8.8.8.8"}
        )
        assert b"403 Forbidden" in hdr
        assert json.loads(deny_json.decode("utf-8"))["code"] == "lan_required"

        async with websockets.connect(
            "ws://127.0.0.1:18769/ws/app",
            additional_headers={"X-Forwarded-For": "8.8.8.8"},
        ) as blocked_ws:
            msg = json.loads(await asyncio.wait_for(blocked_ws.recv(), timeout=2.0))
            assert msg == {
                "type": "error",
                "code": "lan_required",
                "message": "仅限连接场地内网 Wi-Fi (OpenNet-2.4G / OpenNet 5G) 后访问",
            }
            try:
                await asyncio.wait_for(blocked_ws.recv(), timeout=2.0)
                raise AssertionError("Expected non-LAN WS to close")
            except ConnectionClosed as exc:
                assert exc.rcvd is not None and exc.rcvd.code == 1008

        # 4. Web player & Android App share the exact same /ws/app seat arbitration and car control
        async with (
            websockets.connect("ws://127.0.0.1:18769/ws/car") as car1_ws,
            websockets.connect("ws://127.0.0.1:18769/ws/app") as web_ws,
            websockets.connect("ws://127.0.0.1:18769/ws/app") as app_ws,
        ):
            await car1_ws.send(
                json.dumps({"type": "telemetry", "mac": "aa:bb:cc:dd:ee:01", "battery_pct": 88})
            )
            assert json.loads(await asyncio.wait_for(car1_ws.recv(), timeout=2.0)) == {
                "type": "set_car_id",
                "car_id": "A1",
            }

            await web_ws.send(json.dumps({"type": "bind_car", "car_id": "A1", "client_name": "小海豚"}))
            ack = json.loads(await asyncio.wait_for(web_ws.recv(), timeout=2.0))
            assert ack["ok"] is True
            assert ack["car_id"] == "A1"

            # Drain neutral + shake from car1_ws
            await asyncio.wait_for(car1_ws.recv(), timeout=2.0)
            await asyncio.wait_for(car1_ws.recv(), timeout=2.0)

            # Android App sees A1 claimed and cannot steal it
            await app_ws.send(json.dumps({"type": "bind_car", "car_id": "A1", "client_name": "phone-1"}))
            app_ack = json.loads(await asyncio.wait_for(app_ws.recv(), timeout=2.0))
            assert app_ack["ok"] is False

            # Web player drives A1 directly through unified FleetManager
            await web_ws.send(json.dumps({"type": "move", "x": 0.3, "y": 0.7}))
            car_cmd = json.loads(await asyncio.wait_for(car1_ws.recv(), timeout=2.0))
            assert car_cmd == {"type": "move", "x": 0.3, "y": 0.7}

            # Web player unbinds -> car stops and becomes joinable again
            await web_ws.send(json.dumps({"type": "unbind_car"}))
            stop_cmd = json.loads(await asyncio.wait_for(car1_ws.recv(), timeout=2.0))
            assert stop_cmd == {"type": "move", "x": 0.0, "y": 0.0}
    finally:
        await dashboard.stop()
        await hub.stop()
        cam.stop()
