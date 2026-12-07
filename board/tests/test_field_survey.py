import asyncio
import json
from pathlib import Path

import numpy as np
import pytest
import yaml

from ocean_board.config import default_config_path, load_config
from ocean_board.game.engine import GameEngine
from ocean_board.hub.arm_bridge import ArmBridge
from ocean_board.hub.fleet_manager import FleetManager
from ocean_board.vision.camera import MockArenaBackend


async def test_s100_camera_recording_penalizes_the_bound_orange_car(tmp_path):
    base = default_config_path()
    settings = yaml.safe_load(base.read_text(encoding="utf8"))
    settings["map_file"] = str(base.parent / settings["map_file"])
    settings["field_survey_file"] = str(base.parent / "surveys/s100-demo-table.json")
    settings["game"]["manual_trash_setup"] = True
    settings["game"]["continuous_demo"] = False
    config = tmp_path / "field.yaml"
    config.write_text(yaml.safe_dump(settings), encoding="utf8")
    cfg = load_config(config)
    fleet = FleetManager(cfg)
    engine = GameEngine(cfg, MockArenaBackend(cfg.camera), fleet, ArmBridge(cfg))
    # Measured tag vertices in the 1280x720 frame taken at 06:26:55 on December 7.
    points = {11: [[1231,704],[1184,705],[1166,659],[1211,657]],
              10: [[47,591],[89,590],[72,629],[28,631]],
              12: [[1028,196],[998,194],[991,176],[1021,176]],
              13: [[244,198],[274,197],[266,216],[237,217]],
              4: [[414,292],[415,308],[385,312],[386,295]]}
    corners = [np.array([vertices], dtype=np.float32) for vertices in points.values()]
    engine._tracker._detect = lambda gray: (corners, np.array(list(points)).reshape(-1, 1))
    poses = engine._tracker.track(np.zeros((720,1280,3), dtype=np.uint8))
    a2 = poses["A2"]
    assert a2.visible and not poses["A4"].visible
    assert (a2.x, a2.y) == pytest.approx((0.526, 0.495), abs=0.003)
    ratio = engine._detector.danger_overlap_ratio(a2.x, a2.y, yaw_deg=a2.yaw_deg)
    assert ratio == pytest.approx(0.737, abs=0.018)
    assert engine._tracker.pixel_to_world(420,375,1280,720) == pytest.approx((0.546,0.455), abs=0.002)
    messages = []
    class Car:
        async def send(self, message):
            messages.append(json.loads(message))
    await fleet.on_car_telemetry(Car(), {"type":"telemetry", "car_id":"A2"})
    await engine.start_match("4p0ai")
    fleet.update_pose("A2", a2)
    for t in (10, 10.1, 10.21, 13.22):
        await engine._update_penalties(t)
    assert [m["mode"] for m in messages if m["type"] == "light"][-2:] == [9, 10]
    assert fleet.get_slot("A2").penalty_state == "IMMUNE"
    x, y = cfg.arena.whirlpool.lower_edge_reference_m
    assert 0.34 < engine._detector.danger_overlap_ratio(x, y, yaw_deg=172) < 0.36
    # Same stationary A2 in the next live camera sequence; the center shifted ~3 mm.
    assert 0.31 < engine._detector.danger_overlap_ratio(0.496, 0.349, yaw_deg=176.2) < 0.33
    assert engine._detector.danger_overlap_ratio(x, y - 0.005, yaw_deg=172) < 0.30
