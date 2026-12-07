import asyncio
import json
import numpy as np
import pytest
from ocean_board.config import load_config
from ocean_board.game.ai_bot import AIBotController, GridPlanner, _steer_toward
from ocean_board.game.engine import GameEngine
from ocean_board.hub.arm_bridge import ArmBridge
from ocean_board.hub.fleet_manager import FleetManager
from ocean_board.hub.ws_server import HubWsServer, AppClientSession
from ocean_board.protocol import CarPoseSnapshot, ArmResultMsg
from ocean_board.vision.camera import MockArenaBackend
from ocean_board.vision.field_detector import FieldDetector, TrashItem
from ocean_board.vision.marker_tracker import MarkerTracker


class RecordingWs:
    def __init__(self):
        self.msgs = []

    async def send(self, payload):
        self.msgs.append(json.loads(payload))


@pytest.fixture
def cfg():
    c = load_config()
    c.game.continuous_demo = False
    c.game.manual_trash_setup = False
    return c


@pytest.fixture
def engine(cfg):
    return GameEngine(
        cfg, MockArenaBackend(cfg.camera), FleetManager(cfg), ArmBridge(cfg)
    )


def test_print_map_conversion(cfg):
    assert list(cfg.cars) == ["A1", "A2", "A3", "A4"]
    assert [c.spawn for c in cfg.cars.values()] == [
        (0.1, 0.69),
        (0.1, 0.53),
        (0.1, 0.37),
        (0.1, 0.21),
    ]
    assert cfg.penalty.car_size_m == 0.08
    assert cfg.arena.harbor_rect == (0.03, 0.17, 0.17, 0.73)
    assert cfg.arena.arm_zone_rect == (0.815, 0.365, 0.985, 0.535)
    assert [i.rect for i in cfg.arena.islands] == [
        (0.3225, 0.1825, 0.4375, 0.2975),
        (1.075, 0.695, 1.145, 0.765),
        (0.725, 0.165, 0.795, 0.235),
        (1.16, 0.075, 1.31, 0.225),
    ]
    assert [round((i.rect[2] - i.rect[0]) * 100, 4) for i in cfg.arena.islands] == [
        11.5,
        7,
        7,
        15,
    ]
    assert cfg.arena.whirlpool.model_dump(exclude_none=True) == dict(cx=0.5, cy=0.45, rx=0.16, ry=0.07)
    assert (cfg.arena.buoy_y_min, cfg.arena.buoy_y_max) == (0.05, 0.85)
    assert [z.rect for z in cfg.arena.zones.values()] == [
        (1.34, 0.4775, 1.74, 0.8175),
        (1.34, 0.3175, 1.74, 0.4375),
        (1.34, 0.1975, 1.74, 0.2975),
        (1.34, 0.0975, 1.74, 0.1775),
    ]


@pytest.mark.parametrize(
    "x,y,zone",
    [
        (1.54, 0.6475, "A_top"),
        (1.54, 0.3775, "A_bot"),
        (1.54, 0.2475, "B_bot"),
        (1.54, 0.1375, "C_bot"),
        (0.5, 0.45, None),
        (1.34, 0.6475, "A_top"),
        (1.34, 0.3775, "A_bot"),
        (1.34, 0.2475, "B_bot"),
        (1.34, 0.1375, "C_bot"),
        (1.54, 0.8175, "A_top"),
        (1.54, 0.4775, None),
        (1.54, 0.4375, "A_bot"),
        (1.54, 0.3175, None),
        (1.54, 0.2975, "B_bot"),
        (1.54, 0.1975, None),
        (1.54, 0.1775, "C_bot"),
        (1.54, 0.0975, None),
        (1.74, 0.6475, None),
        (1.74, 0.3775, None),
        (1.74, 0.2475, None),
        (1.74, 0.1375, None),
        (1.54, 0.4575, None),
        (1.54, 0.3075, None),
        (1.54, 0.1875, None),
    ],
)
def test_exclusive_zones_and_edges(cfg, x, y, zone):
    assert FieldDetector(cfg).locate_zone(x, y) == zone


@pytest.mark.parametrize(
    "kind,zone,expected",
    [
        (t, z, score if t == required else 0)
        for z, required, score in [
            ("A_top", "foam", 2),
            ("A_bot", "foam", 2),
            ("B_bot", "bottle_cap", 4),
            ("C_bot", "fishing_net", 6),
        ]
        for t in ("foam", "bottle_cap", "fishing_net")
    ],
)
def test_category_matrix(cfg, kind, zone, expected):
    assert FieldDetector(cfg).zone_score(kind, zone) == expected


def test_rotated_area_threshold(cfg):
    d = FieldDetector(cfg)
    assert d.danger_overlap_ratio(0.9, 0.834) == pytest.approx(0.30, abs=2e-6)
    assert (
        d.danger_overlap_ratio(0.9, 0.833) < 0.30 < d.danger_overlap_ratio(0.9, 0.835)
    )
    assert d.danger_overlap_ratio(0.9, 0.85, yaw_deg=45) == pytest.approx(0.5, abs=2e-6)
    assert d.danger_overlap_ratio(0.5, 0.45) > 0.99
    assert d.danger_overlap_ratio(0.9, 0.75) == 0
    assert d.danger_overlap_ratio(0.9, 0.066) == pytest.approx(0.30, abs=2e-6)


def test_planner_avoids_solid_obstacles_and_corner_cutting(cfg):
    p = GridPlanner(cfg)
    for start, goal in [
        ((0.23, 0.24), (0.56, 0.24)),
        ((0.73, 0.50), (1.08, 0.50)),
        ((0.10, 0.69), (1.58, 0.68)),
    ]:
        path = p.plan_path(start, goal)
        assert path
        assert all(p.segment_clear(a, b) for a, b in zip([start] + path, path))
    assert not p.plan_path((0.73, 0.5), (0.9, 0.45))
    assert not p.plan_path((0.73, 0.5), (0.38, 0.24))
    p.blocked = [[True] * p.cols for _ in range(p.rows)]
    assert p.plan_path((0.2, 0.2), (1.5, 0.7)) == []


def test_safe_drop_has_no_unsafe_fallback(cfg):
    d = FieldDetector(cfg)
    cfg.arms.safe_drop_points = [
        (0.9, 0.45),
        (0.5, 0.45),
        (1.58, 0.68),
        (0.38, 0.24),
        (0.3, 0.7),
    ]
    assert d.sample_safe_drop_point([]) == (0.3, 0.7)
    with pytest.raises(ValueError):
        d.sample_safe_drop_point([(0.3, 0.7)])


def test_ai_matches_category_and_separate_zone(cfg):
    bot = AIBotController(cfg)
    pose = CarPoseSnapshot(x=0.95, y=0.68, yaw_deg=0, visible=True)
    for kind in ("foam", "bottle_cap", "fishing_net"):
        item = TrashItem(kind, 1.28, 0.55, 200)
        selected = bot._select_target("ai_risky", pose, [item])
        assert selected is not None
        _, name, goal = selected
        assert cfg.arena.zones[name].trash_type == kind
        assert bot._detector.locate_zone(*goal) == name
    assert bot._select_target("ai_safe", pose, [item], remaining_s=0.1) is None


def test_trash_uses_marker_homography(cfg):
    import cv2

    t = MarkerTracker(cfg)
    t._homography = np.array([[0.001, 0, 0.2], [0, -0.001, 0.8], [0, 0, 1.0]])
    d = FieldDetector(cfg, t.pixel_to_world)
    image = np.zeros((720, 1280, 3), np.uint8)
    cv2.circle(image, (1000, 200), 12, (230, 120, 20), -1)
    found = d.detect_trash(image)
    assert len(found) == 1 and (found[0].x, found[0].y) == (1.2, 0.6)


async def push(e, kind="fishing_net", point=(1.54, 0.13), other=False):
    x, y = point
    for step, tx in enumerate((1.28, 1.36, 1.46, x)):
        e._fleet.update_pose("A1", CarPoseSnapshot(x=tx - 0.05, y=y, visible=True))
        if other and step == 3:
            e._fleet.update_pose("A2", CarPoseSnapshot(x=tx + 0.05, y=y, visible=True))
        e._latest_trash = [TrashItem(kind, tx, y, 200)]
        await e._update_trash_and_scoring(10 + step * 0.05)
    for cid in ("A1", "A2"):
        e._fleet.update_pose(cid, CarPoseSnapshot(x=0.2, y=0.7, visible=True))
    await e._update_trash_and_scoring(10.2)


@pytest.mark.parametrize(
    "kind,point,points",
    [
        ("foam", (1.54, 0.64), 2),
        ("bottle_cap", (1.54, 0.24), 4),
        ("fishing_net", (1.54, 0.13), 6),
    ],
)
async def test_fixed_score_settle_once_even_after_occlusion(
    engine, kind, point, points
):
    await push(engine, kind, point)
    for t in np.arange(10.3, 11.7, 0.1):
        await engine._update_trash_and_scoring(float(t))
    await engine._update_trash_and_scoring(11.69)
    assert engine.scores["total"] == 0
    await engine._update_trash_and_scoring(11.71)
    slot = engine._fleet.get_slot("A1")
    assert engine.scores["total"] == slot.score == points
    assert getattr(slot, f"{kind}_count") == 1
    assert engine.build_arena_state("A1")["cars"]["A1"]["recycle_awards"] == [
        {"id": "T1", "trash_type": kind, "zone": engine._detector.locate_zone(*point), "points": points}
    ]
    engine._latest_trash = []
    await engine._update_trash_and_scoring(20)
    engine._latest_trash = [TrashItem(kind, *point, 200)]
    await engine._update_trash_and_scoring(24)
    await engine._update_trash_and_scoring(26)
    assert slot.score == points
    assert len(slot.recycle_awards) == 1


async def test_wrong_category_not_consumed(engine):
    await push(engine, "fishing_net", (1.54, 0.20))
    await engine._update_trash_and_scoring(12)
    assert (
        engine.scores["total"] == 0
        and not next(iter(engine._tracked_trash.values())).scored
    )
    engine._fleet.update_pose("A1", CarPoseSnapshot(x=1.49, y=0.16, visible=True))
    engine._latest_trash = [TrashItem("fishing_net", 1.54, 0.16, 200)]
    await engine._update_trash_and_scoring(12.1)
    engine._fleet.update_pose("A1", CarPoseSnapshot(x=0.2, y=0.7, visible=True))
    await engine._update_trash_and_scoring(12.2)
    for t in np.arange(12.3, 13.9, 0.1):
        await engine._update_trash_and_scoring(float(t))
    assert engine.scores["total"] == 6


async def test_ambiguity_and_recovery_no_score(engine):
    await push(engine, other=True)
    await engine._update_trash_and_scoring(12)
    assert engine.scores["total"] == 0
    next(iter(engine._tracked_trash.values())).last_pusher = "A1"
    engine._fleet.get_slot("A1").penalty_state = "ELIMINATED"
    await engine._update_trash_and_scoring(15)
    assert engine.scores["total"] == 0


async def test_contact_and_slow_drift_reset_settle(engine):
    await push(engine)
    engine._fleet.update_pose("A2", CarPoseSnapshot(x=1.59, y=0.13, visible=True))
    await engine._update_trash_and_scoring(11.5)
    engine._fleet.update_pose("A2", CarPoseSnapshot(x=0.2, y=0.7, visible=True))
    for i in range(12):
        engine._latest_trash = [TrashItem("fishing_net", 1.54 + i * 0.003, 0.13, 200)]
        await engine._update_trash_and_scoring(11.6 + i * 0.2)
    assert engine.scores["total"] == 0


async def test_three_second_immunity_and_third_strike_eliminates(engine):
    f = engine._fleet
    ws = RecordingWs()
    await f.on_car_telemetry(ws, {"type": "telemetry", "car_id": "A1"})
    s = f.get_slot("A1")
    f.set_claimed_by("A1", "phone")
    f.update_pose("A1", CarPoseSnapshot(x=0.5, y=0.49, visible=True))
    await engine._update_penalties(10)
    await engine._update_penalties(10.25)
    assert s.penalty_state == "PENALTY" and s.locked
    assert not await f.send_move("A1", 0, 1)
    await engine._update_penalties(13.3)
    assert (s.penalty_state, s.penalty_count) == ("IMMUNE", 1)
    ws.msgs.clear()
    assert await f.send_move("A1", 0, 1)
    assert ws.msgs[-1]["y"] == 1
    await engine._update_penalties(16.29)
    assert s.penalty_state == "IMMUNE"
    await engine._update_penalties(16.31)
    assert (s.penalty_state, s.penalty_count) == ("PENALTY", 2)
    await engine._update_penalties(19.32)
    assert s.penalty_state == "IMMUNE"
    f.update_pose("A1", CarPoseSnapshot(x=0.9, y=0.7, visible=True))
    await engine._update_penalties(22.33)
    assert s.penalty_state == "NORMAL"
    f.update_pose("A1", CarPoseSnapshot(x=0.5, y=0.49, visible=True))
    await engine._update_penalties(23)
    await engine._update_penalties(23.21)
    assert (s.penalty_state, s.penalty_count) == ("ELIMINATED", 3)
    await engine._unlock_active()
    assert s.locked and not await f.send_move("A1", 0, 1)
    await engine.reset_match()
    assert (s.penalty_state, s.penalty_count) == ("NORMAL", 0)


def test_ties_counts_then_shared_rank(engine):
    s = engine._fleet.all_slots()
    for cid in ("A1", "A2", "A3"):
        s[cid].score = 6
    s["A1"].foam_count = s["A2"].foam_count = 3
    s["A3"].fishing_net_count = 1
    assert [r["rank"] for r in engine._leaderboard()] == [1, 1, 3, 4]


async def test_failed_initial_spawn_leaves_cars_locked(engine):
    await engine.start_match()
    assert (
        engine.match_state == "paused"
        and engine.match_elapsed_s == 0
        and engine.last_error
    )
    assert all(s.locked for s in engine._fleet.all_slots().values())


async def test_finish_locks_all(engine):
    await engine.finish_match()
    assert engine.match_state == "finished" and all(
        s.locked for s in engine._fleet.all_slots().values()
    )
    await asyncio.sleep(0)


async def test_admin_binding_isolation_and_fifth_car(engine, monkeypatch):
    monkeypatch.setenv("OCEAN_ADMIN_PIN", "test-only-pin")
    h = HubWsServer(
        engine._config,
        engine._fleet,
        engine._arm_bridge,
        state_provider=engine.build_arena_state,
        match_command_handler=engine.handle_match_command,
    )
    a, b = AppClientSession(RecordingWs()), AppClientSession(RecordingWs())
    h._app_sessions = {1: a, 2: b}
    await h._handle_app_message(a, {"type": "match_start"})
    assert a.ws.msgs[-1]["code"] == "admin_required" and engine.match_state == "idle"
    car_ws = RecordingWs()
    await engine._fleet.on_car_telemetry(car_ws, {"type": "telemetry", "car_id": "A1"})
    await h._handle_app_message(
        a, {"type": "bind_car", "car_id": "A1", "client_name": "same"}
    )
    assert a.ws.msgs[-1]["ok"]
    await h._handle_app_message(
        b, {"type": "bind_car", "car_id": "A1", "client_name": "same"}
    )
    assert not b.ws.msgs[-1]["ok"]
    await h._handle_app_message(
        b, {"type": "bind_car", "car_id": "A2", "client_name": "other"}
    )
    assert not b.ws.msgs[-1]["ok"]
    await h._handle_app_message(b, {"type": "move", "car_id": "A1", "y": 1})
    assert b.ws.msgs[-1]["code"] == "car_not_bound"
    engine.match_state = "paused"
    await h._handle_app_message(a, {"type": "move", "car_id": "A1", "y": 1})
    assert car_ws.msgs[-1] == {"type": "move", "x": 0.0, "y": 0.0}
    engine.match_state = "idle"
    await h._handle_app_message(a, {"type": "move", "car_id": "A1", "y": 0.5})
    assert car_ws.msgs[-1] == {"type": "move", "x": 0.0, "y": 0.5}
    await h._handle_app_message(a, {"type": "admin_login", "pin": "test-only-pin"})
    assert a.is_admin
    await h._handle_app_message(a, {"type": "set_game_params", "duration_s": 120})
    assert engine.match_remaining_s == 120
    assert (
        await engine._fleet.on_car_telemetry(
            RecordingWs(), {"type": "telemetry", "car_id": "A5"}
        )
        is None
    )


async def test_arm_completion_no_score(engine):
    async def success(*a, **kw):
        return ArmResultMsg(task_id="t", arm_id="a03", status="succeeded")

    engine._arm_bridge.dispatch_task = success
    await engine.trigger_arm_sort("a03", "fishing_net", "C_bot")
    assert engine.scores["total"] == 0
    with pytest.raises(ValueError):
        await engine.trigger_arm_sort("a03", "foam", "C_bot")


@pytest.mark.parametrize("cid", ["A1", "A2", "A3", "A4"])
@pytest.mark.parametrize(
    "goal", [(1.54, 0.64), (1.54, 0.37), (1.54, 0.24), (1.54, 0.13)]
)
def test_all_four_spawns_reach_every_effective_zone(cfg, cid, goal):
    assert GridPlanner(cfg).plan_path(cfg.cars[cid].spawn, goal)


async def test_nine_standard_props_and_home_ack_before_unlock(engine):
    cfg = engine._config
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
    calls = []
    engine._arm_bridge.snapshot = lambda: {"piper_x": {"online": True}}

    async def dispatch(arm, action, params, **kw):
        assert all(s.locked for s in engine._fleet.all_slots().values())
        calls.append((action, params))
        return ArmResultMsg(task_id="t", arm_id=arm, status="succeeded")

    engine._arm_bridge.dispatch_task = dispatch
    await engine.start_match()
    assert engine.match_state == "running"
    assert calls[-1][0] == "home"
    await engine._spawn_batch(cfg.game.refill_per_type)
    types = [p["trash_type"] for a, p in calls if a == "spawn_trash"]
    assert len(types) == 9 and all(types.count(t) == 3 for t in cfg.trash_types)
    assert [a for a, p in calls].count("home") == 2
    assert not cfg.game.extra_refill_enabled


async def test_pause_during_initial_placement_never_unlocks_or_auto_homes(engine):
    cfg = engine._config
    cfg.arms.swept_rect = (0.6, 0.3, 1.0, 0.6)
    cfg.arms.safe_drop_points = [(0.3, 0.7)]
    engine._arm_bridge.snapshot = lambda: {"piper_x": {"online": True}}
    entered, released = asyncio.Event(), asyncio.Event()
    calls = []

    async def dispatch(arm, action, params, **kw):
        calls.append(action)
        entered.set()
        await released.wait()
        return ArmResultMsg(task_id="t", arm_id=arm, status="succeeded")

    engine._arm_bridge.dispatch_task = dispatch
    starting = asyncio.create_task(engine.start_match())
    await entered.wait()
    await engine.pause_match()
    released.set()
    await starting
    assert calls == ["spawn_trash"]
    assert engine.match_state == "paused" and engine.last_error
    await engine.resume_match()
    assert engine.match_state == "paused" and all(
        s.locked for s in engine._fleet.all_slots().values()
    )


async def test_arm_receiver_accepts_only_new_categories():
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "arm_sdk/src"))
    from arm_worker.mock_arm import MockDualArmHandler
    from arm_worker.client_template import DualArmHandler

    arm = MockDualArmHandler()
    for kind in ("foam", "bottle_cap", "fishing_net"):
        assert kind in await arm.handle_piper_x("spawn_trash", {"trash_type": kind})
    with pytest.raises(ValueError):
        await arm.handle_piper_x("spawn_trash", {"trash_type": "plastic"})
    with pytest.raises(NotImplementedError):
        await DualArmHandler().handle_piper_x("home", {})


def test_ai_detaches_from_correctly_classified_prop(cfg):
    bot = AIBotController(cfg)
    pose = CarPoseSnapshot(x=1.4, y=0.68, yaw_deg=0, visible=True)
    assert bot.compute_motion(
        "ai_safe", pose, "NORMAL", [TrashItem("foam", 1.45, 0.68, 200)]
    ) == (0.0, -0.45)


async def test_ai_result_from_before_pause_is_discarded(engine):
    ws = RecordingWs()
    await engine._fleet.on_car_telemetry(ws, {"type": "telemetry", "car_id": "A3"})
    slot = engine._fleet.get_slot("A3")
    slot.locked = False
    slot.pose = CarPoseSnapshot(x=1.35, y=0.55, visible=True)
    engine.match_state = "running"
    engine._ai_bot.compute_motion = lambda *args: (0.0, 0.6)
    await engine._drive_ai(100.0)
    await engine._ai_pending["A3"][0]
    await engine.pause_match()
    await engine.resume_match()
    ws.msgs.clear()
    await engine._drive_ai(100.1)
    assert ws.msgs[-1] == {"type": "move", "x": 0.0, "y": 0.0}


@pytest.mark.parametrize("heading,target", [(0, 90), (0, -90), (170, -170), (-170, 170)])
def test_ai_turn_converges_with_chassis_motor_mixer(heading, target):
    import math

    pose = CarPoseSnapshot(x=0, y=0, yaw_deg=heading, visible=True)
    goal = (math.cos(math.radians(target)), math.sin(math.radians(target)))
    for _ in range(100):
        steer, throttle = _steer_toward(pose, *goal)
        # Chassis contract: left = throttle + steer, right = throttle - steer.
        # Faster left wheel rotates clockwise, decreasing the world-space yaw.
        curved_x = steer * (0.60 + 0.40 * abs(steer))
        curved_y = throttle * (0.65 + 0.35 * abs(throttle))
        left, right = curved_y + curved_x, curved_y - curved_x
        pose.yaw_deg += (right - left) * 5
    error = abs((target - pose.yaw_deg + 180) % 360 - 180)
    assert error < 1


@pytest.mark.parametrize("command", ["match_pause", "estop_all"])
async def test_stop_during_paused_manual_refill_cancels_remaining_batch(engine, command):
    engine.match_state = "paused"
    engine._config.arms.swept_rect = (0.6, 0.3, 1.0, 0.6)
    engine._config.arms.safe_drop_points = [(0.3, 0.7), (0.48, 0.7), (0.7, 0.7)]
    engine._arm_bridge.snapshot = lambda: {"piper_x": {"online": True}}
    entered, released = asyncio.Event(), asyncio.Event()
    calls = []

    async def dispatch(arm, action, params, **kw):
        calls.append(action)
        entered.set()
        await released.wait()
        return ArmResultMsg(task_id="t", arm_id=arm, status="succeeded")

    engine._arm_bridge.dispatch_task = dispatch
    refill = asyncio.create_task(engine.handle_match_command({"type": "arm_spawn"}))
    await entered.wait()
    await engine.handle_match_command({"type": command})
    released.set()
    reply = await refill
    assert calls == ["spawn_trash"]
    assert not reply["ok"] and engine.last_error
    await engine.resume_match()
    assert engine.match_state == "paused"
    assert all(slot.locked for slot in engine._fleet.all_slots().values())


def test_ai_lookahead_does_not_cut_across_obstacle_clearance(cfg, monkeypatch):
    bot = AIBotController(cfg)
    pose = CarPoseSnapshot(x=0.255, y=0.145, yaw_deg=-90, visible=True)
    item = TrashItem("foam", 0.635, 0.24, 200)
    monkeypatch.setattr(bot, "_select_target", lambda *args: (item, "A_top", (1.58, 0.24)))
    commanded = []

    def steer(pose, x, y, speed):
        commanded.append((x, y))
        return 0, speed

    monkeypatch.setattr("ocean_board.game.ai_bot._steer_toward", steer)
    bot.compute_motion("ai_safe", pose, "NORMAL", [item])
    assert commanded
    assert bot._planner.segment_clear((pose.x, pose.y), commanded[0])


def test_rdk_moved_footprint_and_closed_bottom_gap(cfg):
    planner = GridPlanner(cfg)
    start = cfg.cars["A1"].spawn
    assert planner.plan_path(start, (1.22, 0.32))  # old island centre is now water
    assert not planner.plan_path(start, (1.235, 0.15))  # new island centre
    assert not planner.segment_clear((1.05, 0.065), (1.40, 0.065))


def test_separate_zones_have_no_exclusions_or_overlap(cfg):
    from itertools import combinations

    zones = list(cfg.arena.zones.values())
    assert all(not z.exclude for z in zones)
    for a, b in combinations(zones, 2):
        ax0, ay0, ax1, ay1 = a.rect
        bx0, by0, bx1, by1 = b.rect
        assert min(ax1, bx1) <= max(ax0, bx0) or min(ay1, by1) <= max(ay0, by0)


def test_all_zones_aligned_with_symmetric_visible_buoy_margins(cfg):
    zones = [cfg.arena.zones[n].rect for n in ("A_top", "A_bot", "B_bot", "C_bot")]
    assert [r[0] for r in zones] == pytest.approx([1.34] * 4)
    assert [r[2] for r in zones] == pytest.approx([1.74] * 4)
    assert [r[2] - r[0] for r in zones] == pytest.approx([0.40] * 4)
    assert [r[3] - r[1] for r in zones] == pytest.approx([0.34, 0.12, 0.10, 0.08])
    assert [zones[i][1] - zones[i + 1][3] for i in (0, 1, 2)] == pytest.approx([0.04, 0.02, 0.02])
    assert cfg.arena.buoy_y_max - zones[0][3] == pytest.approx(0.0325)
    assert zones[-1][1] - cfg.arena.buoy_y_min == pytest.approx(0.0475)
    # Printed buoy artwork faces the field at Y=5.95/82.55 cm (top-left origin).
    assert 0.8405 - zones[0][3] == pytest.approx(0.023)
    assert zones[-1][1] - 0.0745 == pytest.approx(0.023)
    arm = cfg.arena.arm_zone_rect
    assert (arm[1] + arm[3]) / 2 == pytest.approx(cfg.arena.whirlpool.cy)
    rdk = next(i.rect for i in cfg.arena.islands if i.name == "island_rdk")
    assert zones[2][0] - rdk[2] == pytest.approx(0.03)
    assert rdk[1] - cfg.arena.buoy_y_min == pytest.approx(0.025)

async def test_player_start_requires_first_current_captain(engine):
    engine._config.game.manual_trash_setup = True
    fleet = engine._fleet
    hub = HubWsServer(engine._config, fleet, engine._arm_bridge,
                      state_provider=engine.build_arena_state,
                      match_command_handler=engine.handle_match_command)
    first, second, observer = (AppClientSession(RecordingWs()) for _ in range(3))
    for car, session in (("A2", first), ("A1", second)):
        await fleet.on_car_telemetry(RecordingWs(), {"type": "telemetry", "car_id": car})
        await hub._handle_app_message(session, {"type": "bind_car", "car_id": car, "client_name": "phone-" + car})
        assert session.ws.msgs[-1]["ok"]
    assert engine.build_arena_state()["lobby"] == {"host_car": "A2", "boarded": 2, "capacity": 4}
    for session in (observer, second):
        await hub._handle_app_message(session, {"type": "player_start", "car_id": "A2"})
        assert session.ws.msgs[-1]["ok"] is False
    await hub._handle_app_message(first, {"type": "unbind_car"})
    assert fleet.lobby() == {"host_car": "A1", "boarded": 1, "capacity": 4}
    await hub._handle_app_message(first, {"type": "player_start"})
    assert first.ws.msgs[-1]["ok"] is False
    assert engine.match_state == "idle"
    await asyncio.gather(*(hub._handle_app_message(second, {"type": "player_start"}) for _ in range(2)))
    assert engine.match_state == "running"
    assert [m["ok"] for m in second.ws.msgs if m.get("cmd") == "player_start"].count(True) == 1
    assert fleet.get_slot("A1").claimed_by == "phone-A1"
    assert not second.is_admin
    await hub._handle_app_message(second, {"type": "match_reset"})
    assert second.ws.msgs[-1]["code"] == "admin_required"
    await hub.stop()


async def test_practice_penalties_reset_at_start_and_estop_requires_referee(engine):
    fleet = engine._fleet
    engine._config.game.manual_trash_setup = True
    for cid in ("A1", "A2"):
        await fleet.on_car_telemetry(RecordingWs(), {"type": "telemetry", "car_id": cid})
        fleet.update_pose(cid, CarPoseSnapshot(x=0.5, y=0.45, visible=True))
    fleet.set_claimed_by("A2", "captain")
    for stamp in (10, 10.21, 13.22, 16.23, 19.24, 22.25):
        await engine._update_penalties(stamp, practice=True)
    car = fleet.get_slot("A2")
    assert car.penalty_state == "PENALTY" and car.penalty_count == 0
    assert fleet.get_slot("A1").penalty_state == "NORMAL" and fleet.get_slot("A1").locked
    assert engine.match_elapsed_s == 0 and engine.scores["total"] == 0
    await engine.handle_match_command({"type": "estop_all"})
    assert not (await engine.handle_match_command({"type": "player_start"}))["ok"]
    await engine.finish_match()
    await engine.handle_match_command({"type": "captain_boarded"})
    assert engine.match_state == "finished" and car.locked
    await engine.handle_match_command({"type": "match_reset"})
    assert (await engine.handle_match_command({"type": "player_start"}))["ok"]
    assert engine.match_state == "running" and not car.locked
    assert car.penalty_state == "NORMAL" and car.penalty_count == 0


async def test_new_boarding_after_finish_opens_practice(engine):
    await engine.finish_match()
    fleet = engine._fleet
    hub = HubWsServer(engine._config, fleet, engine._arm_bridge,
                      state_provider=engine.build_arena_state,
                      match_command_handler=engine.handle_match_command)
    await fleet.on_car_telemetry(RecordingWs(), {"type": "telemetry", "car_id": "A1"})
    await hub._handle_app_message(AppClientSession(RecordingWs()), {"type": "bind_car", "car_id": "A1"})
    assert engine.match_state == "idle" and not fleet.get_slot("A1").locked
    assert fleet.lobby()["host_car"] == "A1"
    await hub.stop()


async def test_partial_footprint_not_100_percent_in_zone_does_not_score(engine):
    # Push foam from outside A_top so its center (1.36) is inside A_top [1.34, 1.74],
    # but its left footprint vertex (1.335) still protrudes outside the zone boundary.
    for step, tx in enumerate((1.28, 1.32, 1.36)):
        engine._fleet.update_pose("A1", CarPoseSnapshot(x=tx - 0.05, y=0.64, visible=True))
        fp = ((tx - 0.025, 0.62), (tx + 0.025, 0.62), (tx + 0.025, 0.66), (tx - 0.025, 0.66))
        engine._latest_trash = [TrashItem("foam", tx, 0.64, 900, footprint=fp)]
        await engine._update_trash_and_scoring(10.0 + step * 0.1)
    engine._fleet.update_pose("A1", CarPoseSnapshot(x=0.2, y=0.7, visible=True))
    for t in np.arange(10.3, 12.2, 0.1):
        await engine._update_trash_and_scoring(float(t))
    assert engine.scores["total"] == 0

    # Push further inside so 100% of the footprint is strictly within A_top.
    engine._fleet.update_pose("A1", CarPoseSnapshot(x=1.36, y=0.64, visible=True))
    fp_in = ((1.385, 0.62), (1.435, 0.62), (1.435, 0.66), (1.385, 0.66))
    engine._latest_trash = [TrashItem("foam", 1.41, 0.64, 900, footprint=fp_in)]
    await engine._update_trash_and_scoring(12.3)
    engine._fleet.update_pose("A1", CarPoseSnapshot(x=0.2, y=0.7, visible=True))
    for t in np.arange(12.4, 14.1, 0.1):
        await engine._update_trash_and_scoring(float(t))
    assert engine.scores["total"] == 2
    assert engine._fleet.get_slot("A1").score == 2


async def test_jitter_and_tiny_graze_do_not_steal_ownership(engine):
    # Car A2 parking next to jittering trash (<= 6 mm) cannot acquire last_pusher.
    engine._fleet.update_pose("A2", CarPoseSnapshot(x=1.35, y=0.64, visible=True))
    engine._latest_trash = [TrashItem("foam", 1.40, 0.64, 900)]
    await engine._update_trash_and_scoring(1.0)
    engine._latest_trash = [TrashItem("foam", 1.404, 0.64, 900)]
    await engine._update_trash_and_scoring(1.1)
    assert next(iter(engine._tracked_trash.values())).last_pusher == ""

    # Car A1 pushes from outside into A_top (>= 3 cm), then A2 grazes by only 1 cm: A1 keeps ownership.
    await engine.reset_match()
    engine._fleet.update_pose("A2", CarPoseSnapshot(x=0.2, y=0.7, visible=True))
    await push(engine, "foam", (1.50, 0.64))
    engine._fleet.update_pose("A2", CarPoseSnapshot(x=1.45, y=0.64, visible=True))
    engine._latest_trash = [TrashItem("foam", 1.51, 0.64, 900)]
    await engine._update_trash_and_scoring(10.3)
    engine._fleet.update_pose("A2", CarPoseSnapshot(x=0.2, y=0.7, visible=True))
    for t in np.arange(10.4, 12.1, 0.1):
        await engine._update_trash_and_scoring(float(t))
    assert engine._fleet.get_slot("A1").score == 2
    assert engine._fleet.get_slot("A2").score == 0


async def test_pre_existing_in_zone_and_anti_replay_block_duplicate_scoring(engine):
    # 1. Pre-existing item already inside A_top cannot be nudged for score.
    engine._fleet.update_pose("A1", CarPoseSnapshot(x=1.45, y=0.64, visible=True))
    engine._latest_trash = [TrashItem("foam", 1.50, 0.64, 900)]
    await engine._update_trash_and_scoring(5.0)
    engine._latest_trash = [TrashItem("foam", 1.54, 0.64, 900)]
    await engine._update_trash_and_scoring(5.1)
    engine._fleet.update_pose("A1", CarPoseSnapshot(x=0.2, y=0.7, visible=True))
    for t in np.arange(5.2, 7.0, 0.1):
        await engine._update_trash_and_scoring(float(t))
    assert engine.scores["total"] == 0

    # 2. Valid push scores once; pushing the scored item > 13 cm within A_top or replaying event_id never double-scores.
    await engine.reset_match()
    await push(engine, "foam", (1.42, 0.64))
    for t in np.arange(10.3, 11.9, 0.1):
        await engine._update_trash_and_scoring(float(t))
    assert engine.scores["total"] == 2
    assert len(engine._scored_event_ids) == 1

    # Nudge the scored foam 20 cm further right inside A_top (> 0.13 m normal matching threshold)
    engine._fleet.update_pose("A1", CarPoseSnapshot(x=1.57, y=0.64, visible=True))
    engine._latest_trash = [TrashItem("foam", 1.62, 0.64, 900)]
    await engine._update_trash_and_scoring(12.0)
    engine._fleet.update_pose("A1", CarPoseSnapshot(x=0.2, y=0.7, visible=True))
    for t in np.arange(12.1, 14.0, 0.1):
        await engine._update_trash_and_scoring(float(t))
    assert engine.scores["total"] == 2
    assert len(engine._tracked_trash) == 1


def test_real_prop_detector_separates_foam_cap_net_and_ignores_green_mat(cfg):
    import cv2

    cfg.camera.backend = "opencv"
    cfg.camera.detector_profile = "real"
    t = MarkerTracker(cfg)
    t._homography = np.array([[0.0014, 0, 0.0], [0, -0.00125, 0.90], [0, 0, 1.0]])
    d = FieldDetector(cfg, t.pixel_to_world)

    # Synthetic real-like blue ocean mat + A_top green mat (large, must NOT be detected as bottle_cap)
    img = np.full((720, 1280, 3), (150, 120, 50), dtype=np.uint8)
    # Draw large A_top olive-green mat (BGR ~ (110, 170, 178) -> H~26, S~98, V~178)
    cv2.rectangle(img, (960, 80), (1220, 320), (110, 170, 178), -1)
    # 1. White foam block inside A_top (BGR ~ (215, 225, 240))
    cv2.rectangle(img, (1040, 160), (1085, 200), (215, 225, 240), -1)
    # 2. C'estbon bottle cap in open field: white ring + bright green center logo (BGR ~ (90, 165, 80))
    cv2.circle(img, (400, 300), 16, (215, 220, 230), -1)
    cv2.circle(img, (400, 300), 5, (85, 165, 75), -1)
    # 3. Yellow-green fishing_net ball in open field (away from islands/arm/whirlpool: x=0.50m, y=0.25m)
    cv2.circle(img, (360, 520), 17, (110, 180, 185), -1)

    found = d.detect_trash(img)
    kinds = sorted(item.trash_type for item in found)
    assert kinds == ["bottle_cap", "fishing_net", "foam"]
    foam_item = next(i for i in found if i.trash_type == "foam")
    assert foam_item.zone == "A_top"
    assert foam_item.potential_points == 2


def test_real_prop_detector_separates_adjacent_foams_on_teal_mat(cfg):
    import cv2

    cfg.camera.backend = "opencv"
    cfg.camera.detector_profile = "real"
    t = MarkerTracker(cfg)
    t._homography = np.array([[0.0014, 0, 0.0], [0, -0.00125, 0.90], [0, 0, 1.0]])
    d = FieldDetector(cfg, t.pixel_to_world)

    img = np.full((720, 1280, 3), (150, 120, 50), dtype=np.uint8)
    # Cyan/teal A_top floor mat (BGR ~ (125, 130, 50) -> H ~ 88)
    cv2.rectangle(img, (900, 60), (1240, 320), (125, 130, 50), -1)
    # Two adjacent white foams separated by a 4px mat gap (must not merge or flip to bottle_cap)
    cv2.rectangle(img, (980, 130), (1016, 165), (225, 225, 225), -1)
    cv2.rectangle(img, (1021, 155), (1046, 180), (225, 225, 225), -1)

    found = d.detect_trash(img)
    foams = [i for i in found if i.trash_type == "foam"]
    caps = [i for i in found if i.trash_type == "bottle_cap"]
    assert len(foams) == 2
    assert caps == []


async def test_demo_mode_scoring_tolerates_brief_dropout_and_shimmer(engine):
    engine._demo_mode = True
    engine.match_state = "running"

    # Push foam from outside (x=1.15) into A_top (x=1.36) by A4, then back A4 off.
    for idx, x in enumerate((1.15, 1.25, 1.36)):
        t = 10.0 + idx * 0.2
        engine._fleet.update_pose("A4", CarPoseSnapshot(x=x - 0.06, y=0.64, visible=True))
        engine._latest_trash = [TrashItem("foam", x, 0.64, 900)]
        await engine._update_trash_and_scoring(t)

    engine._fleet.update_pose("A4", CarPoseSnapshot(x=1.00, y=0.64, visible=True))
    # Settle with 0.2s ticks, one brief missed frame (<=0.4s), and small stationary shimmer (<=3cm)
    await engine._update_trash_and_scoring(11.0)
    await engine._update_trash_and_scoring(11.2)
    await engine._update_trash_and_scoring(11.4)
    engine._latest_trash = []
    await engine._update_trash_and_scoring(11.55)
    engine._latest_trash = [TrashItem("foam", 1.375, 0.652, 900)]
    for t in (11.7, 11.9, 12.1, 12.3, 12.55):
        await engine._update_trash_and_scoring(t)

    assert engine.scores["total"] == 2
    assert engine._fleet.get_slot("A4").score == 2
    assert engine._scored_records[-1]["zone"] == "A_top"


async def test_demo_mode_scores_new_prop_entering_right_zone_immediately(engine):
    engine._demo_mode = True
    engine.match_state = "running"

    # Pre-existing item in C_bot must NOT false-score on startup
    engine._latest_trash = [TrashItem("bottle_cap", 1.65, 0.14, 700)]
    await engine._update_trash_and_scoring(1.0)
    await engine._update_trash_and_scoring(1.5)
    assert engine.scores["total"] == 0

    # New fishing_net starts outside and enters C_bot in realistic <12cm frame steps
    engine._fleet.update_pose("A4", CarPoseSnapshot(x=1.48, y=0.24, visible=True))
    for idx, (fx, fy) in enumerate(((1.22, 0.16), (1.31, 0.14), (1.40, 0.13), (1.48, 0.13))):
        engine._latest_trash = [
            TrashItem("bottle_cap", 1.65, 0.14, 700),
            TrashItem("fishing_net", fx, fy, 900),
        ]
        await engine._update_trash_and_scoring(2.0 + idx * 0.1)
    await engine._update_trash_and_scoring(2.55)
    assert engine.scores["C"] == 6
    assert engine.scores["total"] == 6
    assert engine._scored_records[-1]["zone"] == "C_bot"
