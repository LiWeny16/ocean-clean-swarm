from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys

from ocean_board.config import load_config
from ocean_board.game.engine import GameEngine
from ocean_board.hub.arm_bridge import ArmBridge
from ocean_board.hub.dog_bridge import DogBridge
from ocean_board.hub.fleet_manager import FleetManager
from ocean_board.hub.ws_server import HubWsServer
from ocean_board.openwrt_config import sync_config_from_openwrt
from ocean_board.vision.camera import create_camera
from ocean_board.web.dashboard import DashboardServer
from ocean_board.web.monitor import MonitorService


async def run_controller(config_path: str | None, camera_override: str | None) -> None:
    cfg = load_config(config_path)
    sync_config_from_openwrt(cfg)
    if camera_override:
        cfg.camera.backend = camera_override  # type: ignore[assignment]

    camera = create_camera(cfg.camera)
    fleet = FleetManager(cfg)
    arm_bridge = ArmBridge(cfg)
    dog_bridge = DogBridge(cfg)
    engine = GameEngine(cfg, camera, fleet, arm_bridge, dog_bridge=dog_bridge)
    hub = HubWsServer(
        cfg,
        fleet,
        arm_bridge,
        dog_bridge=dog_bridge,
        state_provider=engine.build_arena_state,
        match_command_handler=engine.handle_match_command,
    )
    monitor_service = MonitorService(
        cfg,
        engine.build_arena_state,
        apps_provider=hub.app_sessions_snapshot,
        vision_provider=engine.vision_snapshot,
        frame_provider=engine.latest_frame_jpeg,
    )
    dashboard = DashboardServer(
        cfg,
        engine.build_arena_state,
        monitor_service=monitor_service,
        recording_engine=engine,
    )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    await hub.start()
    await dashboard.start()
    try:
        await engine.run(hub, stop_event)
    finally:
        await fleet.send_estop_all()
        await arm_bridge.estop_all()
        await dashboard.stop()
        await hub.stop()
        camera.stop()


def cli() -> None:
    parser = argparse.ArgumentParser(description="Ocean Clean Swarm RDK S100 Master Controller")
    parser.add_argument("--config", type=str, default=None, help="Path to arena.yaml")
    parser.add_argument(
        "--camera",
        choices=["auto", "orbbec", "opencv", "mock"],
        default=None,
        help="Override camera backend",
    )
    parser.add_argument("--log-level", default="INFO", help="Logging level (INFO, DEBUG, ...)")
    args = parser.parse_args()

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    try:
        asyncio.run(run_controller(args.config, args.camera))
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    cli()
