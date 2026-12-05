from __future__ import annotations

from ocean_board.config import load_config
from ocean_board.hub.arm_bridge import ArmBridge
from ocean_board.hub.fleet_manager import FleetManager
from ocean_board.vision.camera import MockArenaBackend
from ocean_board.vision.marker_tracker import MarkerTracker


class DummyWs:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, msg: str) -> None:
        self.sent.append(msg)


async def test_fleet_auto_assign_and_role_guard() -> None:
    cfg = load_config()
    fleet = FleetManager(cfg)

    ws1 = DummyWs()
    cid1 = await fleet.on_car_telemetry(ws1, {"type": "telemetry", "mac": "aa:bb:cc:dd:ee:01", "ip": "192.168.1.101"})
    assert cid1 == "A1"
    assert any("set_car_id" in msg for msg in ws1.sent)

    await fleet.set_locked("A1", False)
    # Player can move A1
    assert await fleet.send_move("A1", 0.5, 0.8, source="player") is True

    # Player cannot hijack A3 (AI bot)
    ws5 = DummyWs()
    cid5 = await fleet.on_car_telemetry(ws5, {"type": "telemetry", "mac": "aa:bb:cc:dd:ee:05", "car_id": "A3"})
    assert cid5 == "A3"
    assert await fleet.send_move("A3", 0.5, 0.5, source="player") is False
    await fleet.set_locked("A3", False)
    assert await fleet.send_move("A3", 0.5, 0.5, source="ai_bot") is True


def test_mock_camera_marker_tracking() -> None:
    cfg = load_config()
    cam = MockArenaBackend(cfg.camera)
    cam.start()
    pkt = cam.read()
    tracker = MarkerTracker(cfg)
    poses = tracker.track(pkt.color_bgr)
    assert all(poses[cid].visible for cid in ("A1", "A2", "A3", "A4"))


async def test_arm_bridge_register_and_dispatch() -> None:
    cfg = load_config()
    bridge = ArmBridge(cfg)
    arm_ws = DummyWs()
    await bridge.handle_arm_message(arm_ws, {"type": "arm_register", "arms": ["piper_x", "a03"], "version": "1.0.0"})
    snap = bridge.snapshot()
    assert snap["piper_x"]["online"] is True
    assert snap["a03"]["online"] is True
