from __future__ import annotations

import asyncio
import json

import pytest
from pydantic import ValidationError

from ocean_board.config import CameraConfig, load_config
from ocean_board.game.engine import GameEngine
from ocean_board.hub.arm_bridge import ArmBridge
from ocean_board.hub.fleet_manager import FleetManager
from ocean_board.hub.ws_server import AppClientSession, HubWsServer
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

    fleet.set_claimed_by("A1", "phone")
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


async def test_reconnected_car_stops_before_accepting_motion() -> None:
    cfg = load_config()
    fleet = FleetManager(cfg)
    first, second = DummyWs(), DummyWs()
    telemetry = {"type": "telemetry", "car_id": "A1", "mac": "aa:bb:cc:dd:ee:01"}
    assert await fleet.on_car_telemetry(first, telemetry) == "A1"
    fleet.set_claimed_by("A1", "phone")
    await fleet.set_locked("A1", False)
    assert await fleet.send_move("A1", 0.2, 0.7)

    assert await fleet.on_car_telemetry(second, telemetry) == "A1"
    assert json.loads(second.sent[0]) == {"type": "move", "x": 0.0, "y": 0.0}
    assert await fleet.on_car_telemetry(first, telemetry) is None
    fleet.on_car_disconnected(first)
    assert fleet.get_slot("A1").ws is second
    assert await fleet.send_move("A1", 0.1, 0.4)


async def test_stale_telemetry_blocks_motion_and_triggers_stop() -> None:
    cfg = load_config()
    fleet = FleetManager(cfg)
    ws = DummyWs()
    await fleet.on_car_telemetry(ws, {"type": "telemetry", "car_id": "A1"})
    fleet.set_claimed_by("A1", "phone")
    await fleet.set_locked("A1", False)
    assert await fleet.send_move("A1", 0.2, 0.5)
    fleet.get_slot("A1").last_seen_ts -= cfg.network.car_telemetry_timeout_s

    assert not await fleet.send_move("A1", 0.5, 0.5)
    await fleet.watchdog_tick()
    assert json.loads(ws.sent[-1]) == {"type": "move", "x": 0.0, "y": 0.0}


async def test_fleet_stop_locks_every_car_before_delivering_commands() -> None:
    cfg = load_config()
    fleet = FleetManager(cfg)
    slow_started, fast_stopped = asyncio.Event(), asyncio.Event()

    class SlowWs:
        async def send(self, msg: str) -> None:
            slow_started.set()
            await asyncio.Event().wait()

    class FastWs:
        async def send(self, msg: str) -> None:
            if json.loads(msg) == {"type": "move", "x": 0.0, "y": 0.0}:
                fast_stopped.set()

    await fleet.on_car_telemetry(SlowWs(), {"type": "telemetry", "car_id": "A1"})
    await fleet.on_car_telemetry(FastWs(), {"type": "telemetry", "car_id": "A2"})
    await fleet.set_locked("A1", False)
    await fleet.set_locked("A2", False)

    stopping = asyncio.create_task(fleet.send_estop_all())
    await asyncio.wait_for(slow_started.wait(), 1)
    await asyncio.wait_for(fast_stopped.wait(), 1)
    assert all(slot.locked for slot in fleet.all_slots().values())
    await asyncio.wait_for(stopping, 1)


async def test_concurrent_app_switches_cannot_claim_the_same_car(monkeypatch) -> None:
    cfg = load_config()
    fleet = FleetManager(cfg)
    fleet.set_role("A3", "player")
    await fleet.on_car_telemetry(DummyWs(), {"type": "telemetry", "car_id": "A1"})
    await fleet.on_car_telemetry(DummyWs(), {"type": "telemetry", "car_id": "A2"})
    await fleet.on_car_telemetry(DummyWs(), {"type": "telemetry", "car_id": "A3"})
    hub = HubWsServer(cfg, fleet, ArmBridge(cfg))
    first = AppClientSession(ws=DummyWs(), bound_car_id="A1", client_name="first")
    second = AppClientSession(ws=DummyWs(), bound_car_id="A2", client_name="second")
    fleet.set_claimed_by("A1", first.client_name)
    fleet.set_claimed_by("A2", second.client_name)
    hub._app_sessions = {id(session.ws): session for session in (first, second)}
    stopping, released = asyncio.Event(), asyncio.Event()

    async def stop(car_id: str) -> bool:
        if car_id == "A1":
            stopping.set()
            await released.wait()
        return True

    monkeypatch.setattr(fleet, "send_stop", stop)
    first_switch = asyncio.create_task(hub._claim_player_car(first, "A3", "first"))
    await asyncio.wait_for(stopping.wait(), 1)
    second_switch = asyncio.create_task(hub._claim_player_car(second, "A3", "second"))
    await asyncio.sleep(0)
    released.set()

    assert await asyncio.wait_for(first_switch, 1) is True
    assert await asyncio.wait_for(second_switch, 1) is False
    assert first.bound_car_id == "A3"
    assert second.bound_car_id == "A2"


async def test_mobile_estop_latches_dog_and_requires_confirmed_admin_resume() -> None:
    cfg = load_config()
    fleet = FleetManager(cfg)
    hub = HubWsServer(cfg, fleet, ArmBridge(cfg))
    dog = DummyWs()
    await hub._dog_bridge.handle_message(dog, {"type": "dog_register", "host_control": True})
    assert json.loads(dog.sent[-1]) == {"type": "dog_control", "action": "sync"}

    lobby = AppClientSession(ws=DummyWs())
    await hub._handle_app_message(lobby, {"type": "estop"})
    assert json.loads(dog.sent[-1]) == {"type": "dog_control", "action": "stop"}
    assert hub._dog_bridge.snapshot()["stopped"]
    assert not await hub._dog_bridge.react("cheer")
    await hub._handle_app_message(lobby, {"type": "dog_resume"})
    assert json.loads(lobby.ws.sent[-1])["code"] == "admin_required"

    reconnected = DummyWs()
    hub._dog_bridge.on_disconnected(dog)
    await hub._dog_bridge.handle_message(reconnected, {"type": "dog_register", "host_control": True})
    assert json.loads(reconnected.sent[-1]) == {"type": "dog_control", "action": "stop"}
    admin = AppClientSession(ws=DummyWs(), is_admin=True)
    resuming = asyncio.create_task(hub._handle_app_message(admin, {"type": "dog_resume"}))
    await asyncio.wait_for(_wait_for_message(reconnected, "resume"), timeout=1)
    await hub._dog_bridge.handle_message(reconnected, {"type": "dog_control_ack", "action": "resume", "stopped": False})
    await asyncio.wait_for(resuming, timeout=1)
    assert json.loads(admin.ws.sent[-1])["ok"] is True

    car = DummyWs()
    await fleet.on_car_telemetry(car, {"type": "telemetry", "car_id": "A2"})
    await hub._handle_app_message(lobby, {"type": "bind_car", "car_id": "A2", "client_name": "phone"})
    await hub._handle_app_message(lobby, {"type": "estop", "car_id": "A2"})
    assert {"type": "move", "x": 0.0, "y": 0.0} in map(json.loads, car.sent)
    assert json.loads(reconnected.sent[-1]) == {"type": "dog_control", "action": "stop"}
    await asyncio.gather(*hub._command_tasks)


async def test_pregame_estop_keeps_rebound_car_locked_until_reset() -> None:
    cfg = load_config()
    fleet = FleetManager(cfg)
    arms = ArmBridge(cfg)
    engine = GameEngine(cfg, MockArenaBackend(cfg.camera), fleet, arms)
    hub = HubWsServer(cfg, fleet, arms, state_provider=engine.build_arena_state)
    vehicle = DummyWs()
    await fleet.on_car_telemetry(vehicle, {"type": "telemetry", "car_id": "A2"})
    phone = AppClientSession(ws=DummyWs())
    claim = {"type": "bind_car", "car_id": "A2", "client_name": "captain"}
    move = {"type": "move", "car_id": "A2", "x": 0.1, "y": 0.4}
    await hub._handle_app_message(phone, claim)
    await hub._handle_app_message(phone, move)
    assert json.loads(vehicle.sent[-1]) == {"type": "move", "x": 0.1, "y": 0.4}
    assert not fleet.get_slot("A2").locked

    await engine.handle_match_command({"type": "estop_all"})
    await hub._handle_app_message(phone, {"type": "unbind_car"})
    await hub._handle_app_message(phone, claim)
    await hub._handle_app_message(phone, move)
    assert json.loads(vehicle.sent[-1]) == {"type": "move", "x": 0.0, "y": 0.0}
    assert fleet.get_slot("A2").locked

    await engine.reset_match()
    await hub._handle_app_message(phone, move)
    assert json.loads(vehicle.sent[-1]) == {"type": "move", "x": 0.1, "y": 0.4}
    await asyncio.gather(*hub._command_tasks)


async def _wait_for_message(ws: DummyWs, action: str) -> None:
    while not any(json.loads(message).get("action") == action for message in ws.sent):
        await asyncio.sleep(0)


def test_corner_calibration_is_required_and_expires(monkeypatch) -> None:
    from ocean_board.vision import marker_tracker

    now = [100.0]
    monkeypatch.setattr(marker_tracker, "monotonic", lambda: now[0])
    cfg = load_config()
    tracker = MarkerTracker(cfg)
    full_frame = MockArenaBackend(cfg.camera).read().color_bgr
    missing_corner = full_frame.copy()
    missing_corner[:100, :100] = 235

    assert not any(p.visible for p in tracker.track(missing_corner).values())
    with pytest.raises(ValueError, match="calibrated"):
        tracker.pixel_to_world(100, 100, cfg.camera.width, cfg.camera.height)

    assert tracker.track(full_frame)["A1"].visible
    now[0] += cfg.camera.calibration_max_age_s / 2
    assert tracker.track(missing_corner)["A1"].visible
    now[0] += cfg.camera.calibration_max_age_s
    assert not any(p.visible for p in tracker.track(missing_corner).values())
    assert tracker.track(full_frame)["A1"].visible


def test_corner_calibration_uses_measured_marker_centers() -> None:
    cfg = load_config()
    frame = MockArenaBackend(cfg.camera).read().color_bgr
    default_pose = MarkerTracker(cfg).track(frame)["A1"]
    bounds = (0.18, 0.11, 1.37, 0.81)
    cfg.camera = CameraConfig.model_validate(
        {**cfg.camera.model_dump(), "corner_marker_rect_m": bounds}
    )
    measured_pose = MarkerTracker(cfg).track(frame)["A1"]
    left, bottom, right, top = bounds

    assert default_pose.visible and measured_pose.visible
    assert measured_pose.x == pytest.approx(
        left + default_pose.x * (right - left) / cfg.arena.width_m, abs=0.002
    )
    assert measured_pose.y == pytest.approx(
        bottom + default_pose.y * (top - bottom) / cfg.arena.height_m, abs=0.002
    )


def test_camera_rejects_inverted_corner_marker_rectangle() -> None:
    with pytest.raises(ValidationError, match="positive width and height"):
        CameraConfig(corner_marker_rect_m=(0.5, 0.0, 0.4, 0.8))


async def test_ai_stops_when_car_pose_is_lost() -> None:
    from ocean_board.game.engine import GameEngine

    cfg = load_config()
    fleet = FleetManager(cfg)
    engine = GameEngine(cfg, MockArenaBackend(cfg.camera), fleet, ArmBridge(cfg))
    ws = DummyWs()
    await fleet.on_car_telemetry(ws, {"type": "telemetry", "car_id": "A3"})
    await fleet.set_locked("A3", False)
    engine.match_state = "running"
    assert await fleet.send_move("A3", 0.0, 0.5, source="ai_bot")
    await engine._drive_ai(100.0)
    assert json.loads(ws.sent[-1]) == {"type": "move", "x": 0.0, "y": 0.0}
    assert "A3" not in engine._ai_pending


async def test_open_play_feeds_all_phones_and_welcomes_each_new_captain() -> None:
    cfg = load_config()
    fleet = FleetManager(cfg)
    hub = HubWsServer(cfg, fleet, ArmBridge(cfg))
    dog, car = DummyWs(), DummyWs()
    await hub._dog_bridge.handle_message(dog, {"type": "dog_register", "dog_id": "vbot"})
    await fleet.on_car_telemetry(car, {"type": "telemetry", "car_id": "A3"})
    await fleet.set_locked("A3", False)
    assert fleet.snapshot()["A3"]["display_name"] == "地瓜3号"
    assert not fleet.snapshot()["A1"]["joinable"]  # offline car cannot be joined
    assert fleet.snapshot()["A3"]["control_mode"] == "ai"
    assert fleet.snapshot()["A3"]["joinable"]
    assert await fleet.send_move("A3", 0.0, 0.4, source="ai_bot")

    first = AppClientSession(ws=DummyWs())
    second = AppClientSession(ws=DummyWs())
    hub._app_sessions = {id(session.ws): session for session in (first, second)}
    await hub._handle_app_message(first, {"type": "bind_car", "car_id": "A1", "client_name": "phone-1"})
    assert not json.loads(first.ws.sent[-1])["ok"]
    assert "离线" in json.loads(first.ws.sent[-1])["message"]

    bind = {"type": "bind_car", "car_id": "A3", "client_name": "phone-1"}
    await hub._handle_app_message(first, bind)
    await hub._handle_app_message(first, bind)
    await asyncio.gather(*hub._command_tasks)
    assert json.loads(first.ws.sent[-1])["ok"]
    assert fleet.snapshot()["A3"]["control_mode"] == "human"
    assert not fleet.snapshot()["A3"]["joinable"]
    assert {"type": "move", "x": 0.0, "y": 0.0} in map(json.loads, car.sent)
    welcomes = [p for p in map(json.loads, dog.sent) if p["type"] == "dog_react"]
    assert len(welcomes) == 1
    assert welcomes[0]["motion"] == "cheer_wiggle"
    assert "地瓜3号" in welcomes[0]["text"] or "3号" in welcomes[0]["text"]

    await hub._handle_app_message(second, {**bind, "client_name": "phone-2"})
    assert not json.loads(second.ws.sent[-1])["ok"]
    await hub._handle_app_message(first, {"type": "unbind_car"})
    assert fleet.snapshot()["A3"]["control_mode"] == "ai"
    assert fleet.snapshot()["A3"]["joinable"]
    await hub._handle_app_message(second, {**bind, "client_name": "phone-2"})
    await asyncio.gather(*hub._command_tasks)
    assert json.loads(second.ws.sent[-1])["ok"]
    assert fleet.snapshot()["A3"]["claimed_by"] == "phone-2"
    welcomes = [p for p in map(json.loads, dog.sent) if p["type"] == "dog_react"]
    assert len(welcomes) == 2
    assert welcomes[1]["text"] != welcomes[0]["text"]


def test_uvc_uses_device_path_and_filters_depth_frames(monkeypatch) -> None:
    import numpy as np
    from ocean_board.vision import camera

    cfg = load_config().camera
    cfg.device_path = "/dev/v4l/by-id/arena-rgb"
    frames = iter((np.zeros((8, 8), dtype=np.uint16), np.full((8, 8), 110, dtype=np.uint8)))

    class Capture:
        def isOpened(self):
            return True

        def set(self, *_args):
            return True

        def read(self):
            return True, next(frames)

    def capture(device):
        assert device == cfg.device_path
        return Capture()

    monkeypatch.setattr(camera.cv2, "VideoCapture", capture)
    backend = camera.OpenCVUvcBackend(cfg)
    backend.start()
    assert backend.read() is None
    packet = backend.read()
    assert packet.color_bgr.shape == (8, 8, 3)
    assert (packet.color_bgr == 110).all()


def test_auto_camera_waits_for_hardware_without_mock_coordinates(monkeypatch) -> None:
    from ocean_board.vision import camera

    class OfflineCapture:
        def isOpened(self):
            return False

        def release(self):
            pass

    def sdk_unavailable(_camera):
        raise ImportError("Gemini SDK not installed")

    monkeypatch.setattr(camera.OrbbecGemini335Backend, "start", sdk_unavailable)
    monkeypatch.setattr(camera.cv2, "VideoCapture", lambda _device: OfflineCapture())
    cfg = load_config().camera
    cfg.backend = "auto"
    backend = camera.create_camera(cfg)
    assert backend.read() is None


async def test_idle_vbot_stays_online_until_socket_closes(monkeypatch) -> None:
    from types import SimpleNamespace
    from ocean_board.hub import dog_bridge

    now = [100.0]
    monkeypatch.setattr(dog_bridge, "time", SimpleNamespace(monotonic=lambda: now[0]), raising=False)
    dog = dog_bridge.DogBridge(load_config())
    first, second = DummyWs(), DummyWs()
    await dog.handle_message(first, {"type": "dog_register"})
    now[0] += 60
    assert dog.online

    await dog.handle_message(second, {"type": "dog_register"})
    await dog.handle_message(first, {"type": "dog_state", "loco_action": "old"})
    dog.on_disconnected(first)
    assert dog.online
    assert dog.snapshot()["loco_action"] != "old"
    dog.on_disconnected(second)
    assert not dog.online
