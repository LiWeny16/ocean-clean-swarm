import json
from pathlib import Path
import sys

from ocean_board.config import load_config
from ocean_board.hub.arm_bridge import ArmBridge

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "arm_sdk" / "src"))
from arm_worker.a03_show import Show, POSES, install_poses


class Socket:
    def __init__(self):
        self.messages = []

    async def send(self, raw):
        self.messages.append(json.loads(raw))


async def test_registered_a03_follows_match_and_estop_latches():
    bridge, x5, duplicate = ArmBridge(load_config()), Socket(), Socket()
    register = {"type":"arm_register", "arms":["a03"], "capabilities":["game_pose"]}
    await bridge.handle_arm_message(x5, register)
    assert x5.messages[-1]["phase"] == "ready"
    await bridge.handle_arm_message(duplicate, register)
    assert not duplicate.messages[-1]["ok"]
    for match, phase in [("running", "playing"), ("paused", "hold"), ("running", "playing")]:
        await bridge.sync_game_phase(match)
        assert x5.messages[-1]["phase"] == phase
    await bridge.estop_all()
    await bridge.sync_game_phase("finished")
    assert x5.messages[-1]["phase"] == "hold"
    bridge.reset_show_estop()
    await bridge.sync_game_phase("idle")
    assert x5.messages[-1]["phase"] == "ready"


def test_pose_targets_and_loss_of_hub_heartbeat(tmp_path):
    path = tmp_path / "poses.json"
    path.write_text('{"operator_saved":[1,2,3,4,5,6]}', encoding="utf8")
    install_poses(path)
    install_poses(path)
    assert json.loads(path.read_text()) == {**POSES, "operator_saved": [1,2,3,4,5,6]}
    commands = []
    def station(name, body=None):
        if name == "state":
            return {"armed":True, "fb_age":0.01, "q_meas":[0]*6}
        commands.append(body.get("name", name))
        return {"msg":"going to " + commands[-1]}
    arm = Show(station)
    for t, phase in [(0,"ready"), (.5,"ready"), (1,"playing"), (1.5,"playing"), (2.25,"playing")]:
        arm.receive(phase, t)
        arm.tick(t)
    arm.tick(4)
    arm.tick(5)
    assert commands == ["game_ready", "game_left", "game_right", "stop"]
