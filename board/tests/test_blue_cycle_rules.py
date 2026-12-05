from __future__ import annotations

import json

from ocean_board.config import load_config
from ocean_board.game.ai_bot import AIBotController, GridPlanner
from ocean_board.game.engine import GameEngine
from ocean_board.hub.arm_bridge import ArmBridge
from ocean_board.hub.dog_bridge import DogBridge
from ocean_board.hub.fleet_manager import FleetManager
from ocean_board.protocol import CarPoseSnapshot
from ocean_board.vision.camera import MockArenaBackend
from ocean_board.vision.field_detector import FieldDetector, TrashItem


class _RecordingWs:
    def __init__(self) -> None:
        self.msgs: list[dict] = []

    async def send(self, payload: str) -> None:
        self.msgs.append(json.loads(payload))


def test_nested_zone_highest_multiplier() -> None:
    cfg = load_config()
    det = FieldDetector(cfg)
    # Inside nested A_bot -> B_bot -> C_bot (1.55..1.69, 0.15..0.29)
    assert det.locate_zone(1.62, 0.22) == ("C_bot", 3)
    # Inside B_bot ring only (1.51..1.73, 0.11..0.33 outside C_bot)
    assert det.locate_zone(1.52, 0.22) == ("B_bot", 2)
    # Inside A_bot outer ring only (1.46..1.78, 0.06..0.38 outside B_bot)
    assert det.locate_zone(1.48, 0.22) == ("A_bot", 1)
    # Inside A_top (1.46..1.78, 0.58..0.84)
    assert det.locate_zone(1.60, 0.70) == ("A_top", 1)
    # Outside any zone
    assert det.locate_zone(0.50, 0.45) == (None, 1)


def test_grid_planner_avoids_islands_and_whirlpool() -> None:
    cfg = load_config()
    planner = GridPlanner(cfg)
    # Straight path from (0.25, 0.45) to (0.55, 0.45) crosses Island island_left (0.34..0.445, 0.3975..0.5025)
    path = planner.plan_path((0.25, 0.45), (0.55, 0.45))
    assert len(path) >= 2
    for wx, wy in path:
        assert not (0.34 <= wx <= 0.445 and 0.3975 <= wy <= 0.5025)


def test_a5_ocean_current_disruptor_pushes_bonus() -> None:
    cfg = load_config()
    bot = AIBotController(cfg)
    bonus = TrashItem(trash_type="bonus", x=1.00, y=0.45, area_px=120.0)
    car_a5 = CarPoseSnapshot(x=0.70, y=0.45, yaw_deg=0.0, visible=True)
    steer, forward = bot.compute_motion("ai_current", car_a5, "NORMAL", [bonus])
    assert forward > 0.0 or abs(steer) > 0.0


async def test_penalty_recovery_and_settled_zone_scoring() -> None:
    cfg = load_config()
    cam = MockArenaBackend(cfg.camera)
    fleet = FleetManager(cfg)
    arm_bridge = ArmBridge(cfg)
    dog_bridge = DogBridge(cfg)
    engine = GameEngine(cfg, cam, fleet, arm_bridge, dog_bridge=dog_bridge)

    ws1 = _RecordingWs()
    await fleet.on_car_telemetry(ws1, {"type": "telemetry", "mac": "aa:00:00:00:00:01", "car_id": "A1"})
    ws1.msgs.clear()

    # Put A1 deep inside the whirlpool center (0.42, 0.70) and simulate > 0.2s debounce -> PENALTY
    fleet.update_pose("A1", CarPoseSnapshot(x=0.42, y=0.70, yaw_deg=0.0, visible=True))
    await engine._update_penalties(10.0)
    await engine._update_penalties(10.25)
    slot = fleet.get_slot("A1")
    assert slot is not None
    assert slot.penalty_state == "PENALTY"
    assert slot.locked is True
    assert any(m.get("type") == "light" and m.get("mode") == 9 for m in ws1.msgs)
    assert await fleet.send_move("A1", 0.0, 0.8, source="player") is False

    # Advance > 3.0s -> RECOVERY (white 1Hz w10 + 50% speed cap)
    ws1.msgs.clear()
    await engine._update_penalties(13.5)
    assert slot.penalty_state == "RECOVERY"
    assert slot.locked is False
    assert slot.speed_cap == 0.5
    assert any(m.get("type") == "light" and m.get("mode") == 10 for m in ws1.msgs)
    assert await fleet.send_move("A1", 0.0, 1.0, source="player") is True
    move_msg = next(m for m in ws1.msgs if m.get("type") == "move")
    assert move_msg["y"] <= 0.51  # capped to 50%

    # Exit whirlpool to clean water -> 0.5s clean -> NORMAL (w2, 100%)
    fleet.update_pose("A1", CarPoseSnapshot(x=1.40, y=0.22, yaw_deg=0.0, visible=True))
    ws1.msgs.clear()
    await engine._update_penalties(14.0)
    await engine._update_penalties(14.6)
    assert slot.penalty_state == "NORMAL"
    assert slot.speed_cap == 1.0
    assert any(m.get("type") == "light" and m.get("mode") == 2 for m in ws1.msgs)

    # Settled zone scoring in NORMAL: A1 pushes a net smoothly (<=0.13m/step) into C_bot (x3) for >1.5s -> +6 pts
    engine.match_state = "running"
    engine._latest_trash = [TrashItem(trash_type="net", x=1.45, y=0.22, area_px=100.0)]
    await engine._update_trash_and_scoring(20.0)  # A1 within 0.12m sets last_pusher="A1"
    fleet.update_pose("A1", CarPoseSnapshot(x=1.50, y=0.22, yaw_deg=0.0, visible=True))
    engine._latest_trash = [TrashItem(trash_type="net", x=1.54, y=0.22, area_px=100.0, zone="B_bot", multiplier=2)]
    await engine._update_trash_and_scoring(20.1)
    engine._latest_trash = [TrashItem(trash_type="net", x=1.62, y=0.22, area_px=100.0, zone="C_bot", multiplier=3)]
    fleet.update_pose("A1", CarPoseSnapshot(x=1.35, y=0.22, yaw_deg=0.0, visible=True))  # detached
    await engine._update_trash_and_scoring(20.2)
    await engine._update_trash_and_scoring(21.8)
    assert slot.score == 6
    assert slot.net_count == 1
    assert engine.scores["C"] == 6
    assert engine.scores["total"] == 6
