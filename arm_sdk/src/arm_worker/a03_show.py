"""S100 match client for the X5 A03 teleop station. The station owns the serial port."""
import argparse
import asyncio
import json
import logging
import math
import os
from pathlib import Path
import tempfile
import time
from urllib.request import Request, urlopen

import websockets


POSES = {"game_ready": [0, 0, 0, 0, 0, 0],
         "game_left": [0, 0, 0, 0, 8, -45], "game_right": [0, 0, 0, 0, 8, 45]}


def install_poses(path):
    original = path.read_bytes()
    poses = json.loads(original)
    if all(poses.get(k) == v for k, v in POSES.items()):
        return
    if any(k in poses and poses[k] != v for k, v in POSES.items()):
        raise ValueError("Existing game pose differs from the reviewed set")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(json.dumps({**poses, **POSES}, ensure_ascii=False, indent=1).encode())
    staged = Path(tmp.name)
    try:
        staged.chmod(path.stat().st_mode)
        if path.read_bytes() != original:
            raise RuntimeError("Station poses changed during installation")
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def station(path, body=None):
    request = Request("http://127.0.0.1:8096/api/" + path,
                      data=None if body is None else json.dumps(body).encode(),
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=0.45) as response:
        return json.load(response)


class Show:
    def __init__(self, api=station):
        self.api = api
        self.phase = "hold"
        self.expires = 0.0
        self.started = None
        self.target = None
        self.local_stop = False

    def receive(self, phase, now):
        if phase not in ("ready", "playing", "hold"):
            phase = "hold"
        if phase != self.phase:
            self.started = None
            if phase == "ready":
                self.local_stop = False
        self.phase, self.expires = phase, now + 1.5

    def hold(self):
        if self.target is not None:
            self.api("stop", {})
            self.target = None
        self.started = None

    def tick(self, now):
        if self.phase == "hold" or now >= self.expires or self.local_stop:
            self.hold()
            return
        state = self.api("state")
        bends = state.get("q_meas") or []
        age = state.get("fb_age")
        if (not state.get("armed") or age is None or not 0 <= age <= 0.5
                or len(bends) != 6 or not all(math.isfinite(x) for x in bends)
                or state.get("grasp") or state.get("obj")):
            self.hold()
            raise ValueError("A03 needs fresh feedback, an empty gripper and local arming")
        if self.target and str(state.get("msg", "")).lower().startswith("hold"):
            self.local_stop = True
            self.target = None
            return
        target = "game_ready"
        if self.phase == "playing":
            if self.started is None and max(abs(x) for x in bends[::2]) <= 5:
                self.started = now
            if self.started is not None:
                target = ("game_left", "game_right")[int((now - self.started) / 1.2) % 2]
        if self.target != target:
            reply = self.api("pose_go", {"name": target})
            if not reply.get("msg", "").startswith("going to " + target):
                self.hold()
                raise ValueError(reply.get("msg", "Pose rejected"))
            self.target = target


async def run(hub):
    show = Show()
    while True:
        try:
            async with websockets.connect(hub) as ws:
                async def send(**data):
                    await ws.send(json.dumps(data))
                await send(type="arm_register", arms=["a03"], capabilities=["game_pose"], version="1.0")
                registered, reported = False, None
                while True:
                    try:
                        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=0.2))
                    except asyncio.TimeoutError:
                        msg = {}
                    if msg.get("type") == "arm_register_ack":
                        registered = "a03" in msg.get("arms", []) and msg.get("ok")
                        if not registered:
                            raise RuntimeError("A03 already has a registered owner")
                    elif registered and msg.get("type") == "arm_game_phase" and msg.get("arm_id") == "a03":
                        show.receive(msg.get("phase"), time.monotonic())
                    elif registered and msg.get("type") == "arm_command":
                        if msg.get("action") == "estop":
                            show.receive("hold", time.monotonic())
                        else:
                            await send(type="arm_ack", arm_id="a03", task_id=msg["task_id"],
                                       accepted=False, message="A03 is in game show mode")
                    if registered:
                        error = None
                        try:
                            await asyncio.to_thread(show.tick, time.monotonic())
                        except (OSError, ValueError) as exc:
                            error = str(exc)
                        state = ("error" if error else "busy" if show.target in ("game_left", "game_right")
                                 else "estopped" if show.phase == "hold" or show.local_stop else "idle")
                        if (state, error) != reported:
                            await send(type="arm_state", arm_id="a03", state=state, error=error)
                            reported = state, error
        except Exception as exc:
            logging.warning("A03 game link: %s", exc)
        finally:
            show.receive("hold", time.monotonic())
            try:
                await asyncio.to_thread(show.hold)
            except OSError as exc:
                logging.warning("Station hold unavailable: %s", exc)
        await asyncio.sleep(1)


def cli():
    parser = argparse.ArgumentParser()
    parser.add_argument("--hub", default="ws://192.168.1.117:8765/ws/arm")
    parser.add_argument("--install-poses", type=Path)
    args = parser.parse_args()
    if args.install_poses:
        install_poses(args.install_poses)
    else:
        asyncio.run(run(args.hub))
