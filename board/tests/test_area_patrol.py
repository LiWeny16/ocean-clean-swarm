import math
import random
import pytest

from ocean_board.config import load_config
from ocean_board.game.ai_bot import AIBotController, AreaPatrol
from ocean_board.protocol import CarPoseSnapshot


@pytest.mark.parametrize("parked_x, accessible", [(0.10, 6), (0.24, 5)])
def test_roof_camera_drives_each_reachable_sector_with_no_trash(parked_x, accessible):
    cfg = load_config()
    bot = AIBotController(cfg)
    settings = cfg.cars["A1"].patrol
    patrol = AreaPatrol(bot.patrol_grid, settings, random.Random(7))
    pose = CarPoseSnapshot(x=0.995, y=0.258, yaw_deg=80, visible=True)
    occupied = [(parked_x, 0.67), (1.47, 0.51)]
    arrived = []
    for _ in range(2000):
        ax, ay = bot.compute_motion("ai_safe", pose, "NORMAL", [], occupied=occupied, patrol=patrol)
        pose.yaw_deg += settings.turn_sign * ax * 36
        angle = math.radians(pose.yaw_deg + settings.roof_yaw_offset_deg)
        start = pose.x, pose.y
        pose.x += 0.044 * ay * math.cos(angle)
        pose.y += 0.044 * ay * math.sin(angle)
        assert patrol.grid.segment_clear(start, (pose.x, pose.y), occupied)
        if patrol.path and math.dist((pose.x, pose.y), patrol.path[-1]) < 0.045:
            arrived.append(patrol.last_sector)
            if len(arrived) == accessible:
                break
    assert len(set(arrived)) == accessible
    assert cfg.cars["A2"].patrol is None


def test_patrol_stops_on_blocked_pose_penalty_or_player_takeover():
    cfg = load_config()
    bot = AIBotController(cfg)
    patrol = AreaPatrol(bot.patrol_grid, cfg.cars["A1"].patrol, random.Random(2))
    pose = CarPoseSnapshot(x=0.995, y=0.258, yaw_deg=80, visible=True)
    for role, state, occupied in [
        ("player", "NORMAL", []), ("ai_safe", "PENALTY", []),
        ("ai_safe", "NORMAL", [(1.01, 0.26)]),
    ]:
        assert bot.compute_motion(role, pose, state, [], occupied=occupied, patrol=patrol) == (0, 0)
    pose.visible = False
    assert bot.compute_motion("ai_safe", pose, "NORMAL", [], patrol=patrol) == (0, 0)
