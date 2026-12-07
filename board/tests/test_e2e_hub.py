from __future__ import annotations

import asyncio
import json

import websockets

from ocean_board.config import load_config
from ocean_board.protocol import CarPoseSnapshot
from ocean_board.game.engine import GameEngine
from ocean_board.hub.arm_bridge import ArmBridge
from ocean_board.hub.dog_bridge import DogBridge
from ocean_board.hub.fleet_manager import FleetManager
from ocean_board.hub.ws_server import HubWsServer
from ocean_board.vision.camera import MockArenaBackend
from ocean_board.web.dashboard import DashboardServer


async def test_full_hub_ws_roundtrip(monkeypatch) -> None:
    monkeypatch.setenv("OCEAN_ADMIN_PIN", "test-only-pin")
    cfg = load_config()
    cfg.game.continuous_demo = False
    cfg.game.manual_trash_setup = False
    cfg.arms.swept_rect = (0.6, 0.3, 1.0, 0.6)
    cfg.arms.safe_drop_points = [
        (0.3, 0.7),
        (0.48, 0.7),
        (0.7, 0.7),
        (0.9, 0.7),
        (1.3, 0.7),
        (0.55, 0.2),
        (0.95, 0.2),
        (1.15, 0.15),
        (1.35, 0.15),
    ]
    cfg.network.ws_host = "127.0.0.1"
    cfg.network.ws_port = 18765
    cfg.network.udp_discover_port = 18766
    cfg.network.web_port = 18080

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
    dashboard = DashboardServer(cfg, engine.build_arena_state)
    await hub.start()
    await dashboard.start()

    try:
        base = "ws://127.0.0.1:18765"
        async with (
            websockets.connect(f"{base}/ws/car") as car_ws,
            websockets.connect(f"{base}/ws/app") as app_ws,
            websockets.connect(f"{base}/ws/arm") as arm_ws,
            websockets.connect(f"{base}/ws/dog") as dog_ws,
        ):
            await dog_ws.send(
                json.dumps(
                    {"type": "dog_register", "dog_id": "vbot", "loco_action": "RL_TROT"}
                )
            )
            dog_ack = json.loads(await asyncio.wait_for(dog_ws.recv(), timeout=2.0))
            assert dog_ack["ok"] is True

            # 1. Car sends telemetry -> auto assigned A1
            await car_ws.send(
                json.dumps(
                    {
                        "type": "telemetry",
                        "mac": "11:22:33:44:55:66",
                        "ip": "192.168.1.150",
                        "battery_pct": 90,
                    }
                )
            )
            car_msg = json.loads(await asyncio.wait_for(car_ws.recv(), timeout=2.0))
            assert car_msg == {"type": "set_car_id", "car_id": "A1"}

            # 2. App binds A1 -> car unlocks for free drive in idle & receives display feedback;
            # locked or paused cars remain stopped.
            await app_ws.send(json.dumps({"type": "bind_car", "car_id": "A1"}))
            bind_ack = json.loads(await asyncio.wait_for(app_ws.recv(), timeout=2.0))
            assert bind_ack["ok"] is True
            neutral = json.loads(await asyncio.wait_for(car_ws.recv(), timeout=2.0))
            assert neutral == {"type": "move", "x": 0.0, "y": 0.0}
            joined = json.loads(await asyncio.wait_for(dog_ws.recv(), timeout=2.0))
            assert joined["event"] == "cheer"
            assert joined["motion"] == "cheer_wiggle"
            assert "地瓜1号" in joined["text"] or "1号" in joined["text"]
            select_fb = json.loads(await asyncio.wait_for(car_ws.recv(), timeout=2.0))
            assert select_fb["type"] == "shake"
            assert select_fb["emotion"] == "laughing"

            await app_ws.send(
                json.dumps({"type": "move", "car_id": "A1", "x": 0.25, "y": 0.6})
            )
            forwarded = json.loads(await asyncio.wait_for(car_ws.recv(), timeout=2.0))
            assert forwarded == {
                "type": "move",
                "x": 0.25,
                "y": 0.6,
            }  # free drive active after boarding in idle
            assert engine.match_state == "idle"
            assert engine.match_elapsed_s == 0.0
            assert engine.scores["total"] == 0

            await app_ws.send(json.dumps({"type": "speed", "car_id": "A1", "coeff": 0.8}))
            speed_cmd = json.loads(await asyncio.wait_for(car_ws.recv(), timeout=2.0))
            assert speed_cmd == {"type": "speed", "coeff": 0.8}

            await fleet.set_locked("A1", True)
            stop_cmd = json.loads(await asyncio.wait_for(car_ws.recv(), timeout=2.0))
            assert stop_cmd == {"type": "move", "x": 0.0, "y": 0.0}
            await app_ws.send(
                json.dumps({"type": "move", "car_id": "A1", "x": 0.25, "y": 0.6})
            )
            blocked = json.loads(await asyncio.wait_for(car_ws.recv(), timeout=2.0))
            assert blocked == {"type": "move", "x": 0.0, "y": 0.0}  # locked car cannot drive

            # 3. Arm registers and handles match_start spawn_trash commands
            await arm_ws.send(
                json.dumps({"type": "arm_register", "arms": ["piper_x", "a03"]})
            )
            reg_ack = json.loads(await asyncio.wait_for(arm_ws.recv(), timeout=2.0))
            assert reg_ack["ok"] is True

            async def _auto_fulfill_spawns() -> list[str]:
                actions: list[str] = []
                for _ in range(7):
                    cmd = json.loads(await asyncio.wait_for(arm_ws.recv(), timeout=3.0))
                    assert cmd["type"] == "arm_command"
                    assert cmd["action"] in ("spawn_trash", "home")
                    if cmd["action"] == "spawn_trash":
                        actions.append(cmd["params"]["trash_type"])
                    await arm_ws.send(
                        json.dumps(
                            {
                                "type": "arm_ack",
                                "task_id": cmd["task_id"],
                                "arm_id": "piper_x",
                                "accepted": True,
                            }
                        )
                    )
                    await arm_ws.send(
                        json.dumps(
                            {
                                "type": "arm_result",
                                "task_id": cmd["task_id"],
                                "arm_id": "piper_x",
                                "status": "succeeded",
                                "duration_s": 0.05,
                            }
                        )
                    )
                return actions

            await app_ws.send(
                json.dumps({"type": "admin_login", "pin": "test-only-pin"})
            )
            assert json.loads(await app_ws.recv())["ok"]
            for cid, car in cfg.cars.items():
                fleet.update_pose(
                    cid, CarPoseSnapshot(x=car.spawn[0], y=car.spawn[1], visible=True)
                )
            arm_task = asyncio.create_task(_auto_fulfill_spawns())
            await app_ws.send(json.dumps({"type": "match_start", "mode": "2p2ai"}))
            assert json.loads(await asyncio.wait_for(car_ws.recv(), timeout=2.0)) == neutral
            spawned_types = await asyncio.wait_for(arm_task, timeout=4.0)
            assert spawned_types.count("foam") == 2
            assert spawned_types.count("bottle_cap") == 2
            assert spawned_types.count("fishing_net") == 2

            ack = json.loads(await asyncio.wait_for(app_ws.recv(), timeout=2.0))
            assert ack["type"] == "match_ack"
            assert ack["match_state"] == "running"

            dog_welcome = json.loads(await asyncio.wait_for(dog_ws.recv(), timeout=2.0))
            assert dog_welcome["event"] == "welcome"

            # 4. Check HTTP Referee Dashboard endpoint
            reader, writer = await asyncio.open_connection("127.0.0.1", 18080)
            writer.write(b"GET /api/state HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            await writer.drain()
            raw_http = await asyncio.wait_for(reader.read(4096), timeout=2.0)
            writer.close()
            assert b"200 OK" in raw_http
            assert b'"match_state": "running"' in raw_http
    finally:
        await dashboard.stop()
        await hub.stop()
        cam.stop()
