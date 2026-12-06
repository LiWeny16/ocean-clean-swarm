"""Vbot ROS2 + WebSocket worker running on 192.168.1.116."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import threading
import time
from typing import Any

import rclpy
from function_msgs.srv import SetSpeak
from geometry_msgs.msg import Twist
from lowlevel_msg.srv import HeadAction
from peripheral_msgs.srv import LightControl, PlayEmotion
from rclpy.duration import Duration
from rclpy.node import Node
from rclpy.qos import (
    DurabilityPolicy,
    HistoryPolicy,
    LivelinessPolicy,
    QoSProfile,
    ReliabilityPolicy,
)
from software_msgs.msg import LocomotionStatus
from software_msgs.srv import LowlevelAction
from speech_msgs.srv import VolumeControl
import websockets
from arena_host import ArenaHost
from model_commentary import ModelCommentary

logger = logging.getLogger("vbot_worker")


class VbotRosBridge(Node):
    """Bridges WebSocket game reaction commands to Vbot ROS2 services & topics."""

    def __init__(self) -> None:
        super().__init__("ocean_vbot_bridge")
        vel_qos = QoSProfile(
            history=HistoryPolicy.KEEP_LAST,
            depth=10,
            reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.VOLATILE,
            lifespan=Duration(nanoseconds=250_000_000),
            deadline=Duration(nanoseconds=100_000_000),
            liveliness=LivelinessPolicy.MANUAL_BY_TOPIC,
            liveliness_lease_duration=Duration(nanoseconds=250_000_000),
        )
        loco_qos = QoSProfile(
            history=HistoryPolicy.KEEP_LAST,
            depth=10,
            reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
        )

        self.vel_pub = self.create_publisher(Twist, "/vel_cmd", vel_qos)
        self.loco_action = ""
        self.create_subscription(LocomotionStatus, "/locomotion/status", self._on_loco, loco_qos)

        self.vol_cli = self.create_client(VolumeControl, "/volume_control")
        self.commentary = ModelCommentary.load()
        self.speak_cli = self.create_client(SetSpeak, "/set_speak")
        self.emotion_cli = self.create_client(PlayEmotion, "/display_node/play_emotion")
        self.light_cli = self.create_client(LightControl, "/light_node/control")
        self.head_cli = self.create_client(HeadAction, "/head_action")
        self.posture_cli = self.create_client(LowlevelAction, "/sm/action/lowlevel")
        self.arena_host: ArenaHost | None = None
        self._busy_lock = threading.Lock()

    def _on_loco(self, msg: LocomotionStatus) -> None:
        self.loco_action = msg.current_action

    def set_volume(self, volume: int) -> None:
        vol = max(0, min(100, int(volume)))
        if not self.vol_cli.service_is_ready():
            return
        for app_name in ("tts", "system"):
            req = VolumeControl.Request()
            req.app_name = app_name
            req.volume = vol
            self.vol_cli.call_async(req)

    def speak(self, text: str, req_id: str):
        if not text or not self.speak_cli.service_is_ready():
            return
        req = SetSpeak.Request()
        req.target_state = 1
        req.mode = SetSpeak.Request.HUMAN_VOICE
        req.req_id = req_id
        req.pre_check = False
        req.machine_language_name = ""
        req.human_language_text = text
        return self.speak_cli.call_async(req)

    def host_velocity(self, forward: float, angular: float) -> None:
        command = Twist()
        command.linear.x = float(forward)
        command.angular.z = float(angular)
        self.vel_pub.publish(command)

    def host_turn(self, angular: float) -> None:
        self.host_velocity(0.0, angular)

    def host_posture(self, action: str, req_id: str) -> None:
        if self.posture_cli.service_is_ready():
            req = LowlevelAction.Request()
            req.target_state = 1
            req.req_id = req_id
            req.mode = {
                "stand": req.FIXED_STAND,
                "laydown": req.FIXED_LAYDOWN,
                "stop": req.SAFE_STOP_SEQUENCE,
            }[action]
            self.posture_cli.call_async(req)

    def interrupt_host_output(self) -> None:
        nonce = time.monotonic_ns()
        if self.speak_cli.service_is_ready():
            req = SetSpeak.Request()
            req.target_state = 0
            req.mode = req.HUMAN_VOICE
            req.req_id = f"ocean-stop-speech-{nonce}"
            future = self.speak_cli.call_async(req)
            future.add_done_callback(self._on_speech_stopped)
        if self.head_cli.service_is_ready():
            req = HeadAction.Request()
            req.target_state = 0
            req.mode = req.ANGLE_CONTROL
            req.req_id = f"ocean-stop-head-{nonce}"
            self.head_cli.call_async(req)

    @staticmethod
    def _on_speech_stopped(future) -> None:
        if not future.cancelled():
            try:
                result = future.result()
            except Exception as exc:
                logger.warning("Arena speech stop unavailable (%s)", type(exc).__name__)
            else:
                if result.success:
                    logger.info("Arena speech stop confirmed by Vbot")
                else:
                    logger.warning("Arena speech stop rejected by Vbot (%s)", result.error_code)

    def stop_host_outputs(self) -> None:
        self.host_turn(0)
        if self.loco_action not in ("", "QUIET_PASSIVE", "PASSIVE", "FIXED_LAYDOWN"):
            self.host_posture("stop", "ocean-stop-posture")
        self.interrupt_host_output()
        if self.emotion_cli.service_is_ready():
            req = PlayEmotion.Request(target_state=0, req_id="ocean-stop-face")
            self.emotion_cli.call_async(req)
        if self.light_cli.service_is_ready():
            req = LightControl.Request(target_state=0, req_id="ocean-stop-light")
            self.light_cli.call_async(req)

    def play_emotion(self, mode: int, req_id: str, duration_ms: int = 3500) -> None:
        if not self.emotion_cli.service_is_ready():
            return
        req = PlayEmotion.Request()
        req.target_state = 1
        req.req_id = req_id
        req.pre_check = False
        req.mode = int(mode)
        req.duration_ms = int(duration_ms)
        self.emotion_cli.call_async(req)

    def set_light(self, rgb: list[int], mode: int, req_id: str, duration_ms: int = 2500) -> None:
        if not self.light_cli.service_is_ready():
            return
        r, g, b = (rgb + [255, 255, 255])[:3]
        req = LightControl.Request()
        req.target_state = 1
        req.req_id = req_id
        req.pre_check = False
        req.mode = int(mode)
        req.red = max(0, min(255, int(r)))
        req.green = max(0, min(255, int(g)))
        req.blue = max(0, min(255, int(b)))
        req.brightness = 230
        req.speed = 1.5
        req.duration_ms = int(duration_ms)
        self.light_cli.call_async(req)

    def _move_head(self, pitch: float, yaw: float, req_id: str, duration_ms: int = 350) -> None:
        if not self.head_cli.service_is_ready():
            return
        req = HeadAction.Request()
        req.target_state = 1
        req.mode = HeadAction.Request.ANGLE_CONTROL
        req.req_id = req_id
        req.pre_check = False
        req.action_path = ""
        req.duration_ms = int(duration_ms)
        req.loop_enabled = False
        req.playback_rate = 1.0
        req.target_angles = [float(pitch), float(yaw)]
        self.head_cli.call_async(req)

    def _publish_twist_burst(self, wz: float, duration_s: float) -> None:
        end_t = time.monotonic() + duration_s
        msg = Twist()
        msg.angular.z = float(wz)
        while time.monotonic() < end_t:
            self.vel_pub.publish(msg)
            time.sleep(0.05)

    def execute_reaction(self, cmd: dict[str, Any]) -> None:
        if self.arena_host:
            self.arena_host.react(cmd)
            return
        if not self._busy_lock.acquire(blocking=False):
            logger.info("Reaction skipped while previous animation is running")
            return
        try:
            req_id = str(cmd.get("req_id", f"dog_{int(time.time()*1000)}"))
            volume = int(cmd.get("volume", 95))
            text = str(cmd.get("text", ""))
            emotion_mode = int(cmd.get("emotion_mode", 81))
            led_rgb = list(cmd.get("led_rgb", [0, 255, 120]))
            led_mode = int(cmd.get("led_mode", 3))
            motion = str(cmd.get("motion", "nod"))
            allow_loco = bool(cmd.get("allow_locomotion", True))

            self.set_volume(volume)
            self.set_light(led_rgb, led_mode, f"{req_id}_led", duration_ms=3000)
            self.play_emotion(emotion_mode, f"{req_id}_emo", duration_ms=3500)
            if text:
                self.speak(text, f"{req_id}_tts")
                if self.commentary:
                    self.commentary.after_speech(
                        str(cmd.get("event", "")),
                        text,
                        lambda remark: self.speak(remark, f"{req_id}_commentary"),
                    )

            if motion == "nod":
                self._move_head(0.24, 0.0, f"{req_id}_h1", 300)
                time.sleep(0.32)
                self._move_head(-0.10, 0.0, f"{req_id}_h2", 300)
                time.sleep(0.32)
                self._move_head(0.0, 0.0, f"{req_id}_h3", 300)
            elif motion == "shake_head":
                for idx, yaw in enumerate((0.35, -0.35, 0.28, 0.0)):
                    self._move_head(0.05, yaw, f"{req_id}_hs{idx}", 260)
                    time.sleep(0.28)
            elif motion == "droop":
                self._move_head(-0.32, 0.0, f"{req_id}_hd1", 600)
                time.sleep(1.5)
                self._move_head(0.0, 0.0, f"{req_id}_hd2", 400)
            elif motion == "cheer_wiggle":
                self._move_head(0.28, 0.0, f"{req_id}_hc1", 300)
                if allow_loco and self.loco_action == "RL_TROT":
                    self._publish_twist_burst(0.95, 0.25)
                    self._publish_twist_burst(-0.95, 0.25)
                    self._publish_twist_burst(0.0, 0.20)
                else:
                    time.sleep(0.5)
                self._move_head(0.0, 0.0, f"{req_id}_hc2", 300)
        finally:
            self._busy_lock.release()


async def ws_loop(hub_url: str, node: VbotRosBridge) -> None:
    while True:
        try:
            logger.info("Connecting to RDK Hub: %s", hub_url)
            async with websockets.connect(hub_url, ping_interval=5, ping_timeout=10) as ws:
                await ws.send(
                    json.dumps(
                        {
                            "type": "dog_register",
                            "dog_id": "vbot",
                            "loco_action": node.loco_action,
                            "host_control": node.arena_host is not None,
                        }
                    )
                )
                async for raw in ws:
                    if not isinstance(raw, str):
                        continue
                    data = json.loads(raw)
                    if data.get("type") == "dog_control":
                        action = data.get("action")
                        if node.arena_host and action in ("stop", "resume", "sync"):
                            enabled = node.arena_host.control(action)
                            await ws.send(json.dumps({"type": "dog_control_ack", "action": action, "stopped": not enabled}))
                    elif data.get("type") == "dog_react":
                        logger.info(
                            "React event=%s motion=%s vol=%s text=%s",
                            data.get("event"),
                            data.get("motion"),
                            data.get("volume"),
                            data.get("text"),
                        )
                        threading.Thread(target=node.execute_reaction, args=(data,), daemon=True).start()
                        await ws.send(
                            json.dumps(
                                {
                                    "type": "dog_ack",
                                    "req_id": data.get("req_id", ""),
                                    "ok": True,
                                }
                            )
                        )
        except Exception as exc:
            if node.arena_host:
                node.arena_host.control("hold")
            logger.warning("Hub connection lost (%s); reconnecting in 2s...", exc)
            await asyncio.sleep(2.0)


def main() -> None:
    parser = argparse.ArgumentParser(description="Vbot Robot Dog WebSocket Worker")
    parser.add_argument("--hub", default="ws://192.168.1.117:8765/ws/dog")
    parser.add_argument("--arena-host", action=argparse.BooleanOptionalAction, default=True,
                        help="Run Vbot as the Blue Cycle host")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    rclpy.init()
    node = VbotRosBridge()
    if args.arena_host:
        node.arena_host = ArenaHost(node, node.commentary, args.hub)
    spin_thread = threading.Thread(target=rclpy.spin, args=(node,), daemon=True)
    spin_thread.start()

    try:
        asyncio.run(ws_loop(args.hub, node))
    except KeyboardInterrupt:
        pass
    finally:
        if node.arena_host:
            node.arena_host.close()
        if node.commentary:
            node.commentary.close()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
