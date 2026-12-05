from __future__ import annotations

import asyncio
import json

import websockets

from ocean_board.config import load_config
from ocean_board.game.engine import GameEngine
from ocean_board.hub.arm_bridge import ArmBridge
from ocean_board.hub.dog_bridge import DogBridge
from ocean_board.hub.fleet_manager import FleetManager
from ocean_board.hub.ws_server import HubWsServer
from ocean_board.vision.camera import MockArenaBackend


async def test_full_hub_ws_roundtrip() -> None:
    cfg = load_config()
    cfg.network.ws_host = "127.0.0.1"
    cfg.network.ws_port = 18765
    cfg.network.udp_discover_port = 18766

    cam = MockArenaBackend(cfg.camera)
    cam.start()
    fleet = FleetManager(cfg)
    arm_bridge = ArmBridge(cfg)
    dog_bridge = DogBridge(cfg)
    engine = GameEngine(cfg, cam, fleet, arm_bridge, dog_bridge=dog_bridge)
    hub = HubWsServer(cfg, fleet, arm_bridge, dog_bridge=dog_bridge, state_provider=engine.build_arena_state)
    await hub.start()

    try:
        base = "ws://127.0.0.1:18765"
        async with websockets.connect(f"{base}/ws/car") as car_ws, websockets.connect(
            f"{base}/ws/app"
        ) as app_ws, websockets.connect(f"{base}/ws/arm") as arm_ws, websockets.connect(
            f"{base}/ws/dog"
        ) as dog_ws:
            await dog_ws.send(json.dumps({"type": "dog_register", "dog_id": "vbot", "loco_action": "RL_TROT"}))
            dog_ack = json.loads(await asyncio.wait_for(dog_ws.recv(), timeout=2.0))
            assert dog_ack["ok"] is True
            # 1. Car sends telemetry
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

            # 2. App binds A1 -> car receives shake/emotion selection feedback, then move
            await app_ws.send(json.dumps({"type": "bind_car", "car_id": "A1"}))
            bind_ack = json.loads(await asyncio.wait_for(app_ws.recv(), timeout=2.0))
            assert bind_ack["ok"] is True
            select_fb = json.loads(await asyncio.wait_for(car_ws.recv(), timeout=2.0))
            assert select_fb["type"] == "shake"
            assert select_fb["emotion"] == "loving"

            await app_ws.send(json.dumps({"type": "move", "car_id": "A1", "x": 0.25, "y": 0.6}))
            forwarded = json.loads(await asyncio.wait_for(car_ws.recv(), timeout=2.0))
            assert forwarded == {"type": "move", "x": 0.25, "y": 0.6}

            # 3. Arm registers and handles sort_trash task
            await arm_ws.send(json.dumps({"type": "arm_register", "arms": ["piper_x", "a03"]}))
            reg_ack = json.loads(await asyncio.wait_for(arm_ws.recv(), timeout=2.0))
            assert reg_ack["ok"] is True

            task_coro = asyncio.create_task(engine.trigger_arm_sort("piper_x", "plastic", "A"))
            cmd = json.loads(await asyncio.wait_for(arm_ws.recv(), timeout=2.0))
            assert cmd["type"] == "arm_command"
            assert cmd["arm_id"] == "piper_x"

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
                        "duration_s": 0.1,
                    }
                )
            )
            await asyncio.wait_for(task_coro, timeout=2.0)
            assert engine.scores["A"] == 10
            assert engine.scores["total"] == 10

            # 4. Dog receives scored reaction and penalty taunt
            dog_scored = json.loads(await asyncio.wait_for(dog_ws.recv(), timeout=2.0))
            assert dog_scored["type"] == "dog_react"
            assert dog_scored["event"] == "scored"
            assert dog_scored["volume"] == 95

            await engine.apply_penalty("A", points=5, taunt=True)
            assert engine.scores["A"] == 5
            dog_taunt = json.loads(await asyncio.wait_for(dog_ws.recv(), timeout=2.0))
            assert dog_taunt["event"] == "taunt"
            assert "你行不行" in dog_taunt["text"]
    finally:
        await hub.stop()
        cam.stop()
