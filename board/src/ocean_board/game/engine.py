from __future__ import annotations

import asyncio
import json
import logging
import math
import random
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ocean_board.config import AppConfig, CarRole, PatrolConfig
from ocean_board.game.ai_bot import AIBotController, AreaPatrol
from ocean_board.hub.arm_bridge import ArmBridge
from ocean_board.hub.dog_bridge import DogBridge
from ocean_board.hub.fleet_manager import FleetManager
from ocean_board.hub.ws_server import HubWsServer
from ocean_board.vision.camera import CameraBackend
from ocean_board.vision.field_detector import FieldDetector, TrashItem
from ocean_board.vision.marker_tracker import MarkerTracker

logger = logging.getLogger(__name__)


@dataclass
class TrackedTrash:
    uid: str
    trash_type: str
    x: float
    y: float
    zone: str | None = None
    footprint: tuple[tuple[float, float], ...] = ()
    last_pusher: str = ""
    last_moved_ts: float = 0.0
    settled_since: float | None = None
    scored: bool = False
    scored_ts: float = 0.0
    scored_zone: str | None = None
    last_seen_ts: float = 0.0
    anchor_x: float = 0.0
    anchor_y: float = 0.0
    entered_from_outside: bool = False
    pre_existing_in_zone: bool = False
    nearby: set[str] = field(default_factory=set)
    push_distance_by_car: dict[str, float] = field(default_factory=dict)


class GameEngine:
    """Moonfall v2: four cars, fixed category scores, nine standard props, 100 seconds."""

    def __init__(
        self,
        config: AppConfig,
        camera: CameraBackend,
        fleet: FleetManager,
        arm_bridge: ArmBridge,
        dog_bridge: DogBridge | None = None,
    ) -> None:
        self._config, self._camera, self._fleet, self._arm_bridge = (
            config,
            camera,
            fleet,
            arm_bridge,
        )
        self._dog_bridge = dog_bridge or DogBridge(config)
        self._tracker = MarkerTracker(config)
        self._detector = FieldDetector(config, self._tracker.pixel_to_world)
        self._ai_bot = AIBotController(config)
        self._demo_mode = bool(config.game.continuous_demo)
        self.match_state = "running" if self._demo_mode else "idle"
        if self._demo_mode:
            self._fleet.set_open_play(True)
        else:
            self._fleet.enable_pregame_drive()
        self.match_elapsed_s = 0.0
        self.match_remaining_s = 0.0 if self._demo_mode else config.game.duration_s
        self._last_tick_ts = time.monotonic()
        self.scores = {"A": 0, "B": 0, "C": 0, "total": 0}
        self.recycled_counts = dict.fromkeys(config.trash_types, 0)
        self._latest_trash: list[TrashItem] = []
        self._tracked_trash: dict[str, TrackedTrash] = {}
        self._next_trash_uid = 1
        self._last_trash_ts = 0.0
        self._scored_event_ids: set[str] = set()
        self._scored_records: list[dict[str, Any]] = []
        self._spawn_40s_done = self._spawn_70s_done = False
        self._rng = random.Random()
        self._bg_tasks: set[asyncio.Task] = set()
        self._epoch = 0
        self.arm_busy = False
        self._starting = False
        self._field_stopped = False
        self.last_error = ""
        self._ai_pending: dict[str, tuple] = {}
        self._ai_requested: dict[str, float] = {}
        self._ai_progress: dict[str, tuple[float, float, float, float]] = {}
        self._patrols: dict[str, tuple[int, int, AreaPatrol]] = {}
        self._latest_frame_bgr: Any = None
        self._latest_frame_ts: float = 0.0
        self._latest_backend: str = config.camera.backend
        self._frame_fps: float = 0.0
        self._camera_lock = threading.Lock()
        self._camera_enabled = True
        self._camera_error = ""
        self._recording_dir = Path(__file__).resolve().parents[3] / "output" / "recordings"
        self._recording_active = False
        self._recording_id = ""
        self._recording_path: Path | None = None
        self._recording_file: Any = None
        self._recording_frames = 0
        self._recording_started_ts = 0.0
        self._recording_last_snap_ts = 0.0
        self._recording_snap_count = 0
        self._last_recorded_file = ""

    def vision_snapshot(self) -> dict[str, Any]:
        now = time.monotonic()
        has_frame = self._latest_frame_bgr is not None
        res = (
            [int(self._latest_frame_bgr.shape[1]), int(self._latest_frame_bgr.shape[0])]
            if has_frame
            else None
        )
        visible_cars = [
            cid for cid, slot in self._fleet.all_slots().items() if slot.pose.visible
        ]
        return {
            "enabled": self._camera_enabled,
            "error": self._camera_error,
            "backend": self._latest_backend,
            "calibrated": self._tracker.calibrated,
            "has_frame": has_frame,
            "frame_age_s": round(now - self._latest_frame_ts, 2) if self._latest_frame_ts > 0 else None,
            "fps": round(self._frame_fps, 1),
            "res": res,
            "trash_count": len(self._latest_trash),
            "visible_cars": visible_cars,
        }

    def recording_status(self) -> dict[str, Any]:
        duration = (
            round(max(0.0, time.monotonic() - self._recording_started_ts), 1)
            if self._recording_active
            else 0.0
        )
        return {
            "active": self._recording_active,
            "id": self._recording_id,
            "frames": self._recording_frames,
            "duration_s": duration,
            "last_file": self._last_recorded_file,
        }

    def _save_recording_snapshot(self, suffix: str) -> None:
        if not self._recording_id or self._latest_frame_bgr is None:
            return
        try:
            import cv2

            ok, buf = cv2.imencode(".jpg", self._latest_frame_bgr, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ok:
                snap_path = self._recording_dir / f"{self._recording_id}-{suffix}.jpg"
                snap_path.write_bytes(buf.tobytes())
        except Exception as exc:
            logger.debug("Snapshot save failed: %s", exc)

    def start_recording(self) -> dict[str, Any]:
        if self._recording_active:
            return self.recording_status()
        self._recording_dir.mkdir(parents=True, exist_ok=True)
        rec_id = f"rec-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
        path = self._recording_dir / f"{rec_id}.jsonl"
        f = path.open("w", encoding="utf-8")
        meta = {
            "type": "meta",
            "id": rec_id,
            "ts": round(time.time(), 3),
            "continuous_demo": self._demo_mode,
            "zones": {
                name: {
                    "label": z.label,
                    "trash_type": z.trash_type,
                    "score": z.score,
                    "rect": z.rect,
                }
                for name, z in self._config.arena.zones.items()
            },
            "game": {
                "score_settle_s": self._config.game.score_settle_s,
                "move_jitter_m": self._config.game.move_jitter_m,
                "min_push_distance_m": self._config.game.min_push_distance_m,
                "require_full_containment": self._config.game.require_full_containment,
                "require_origin_outside_zone": self._config.game.require_origin_outside_zone,
            },
        }
        f.write(json.dumps(meta, ensure_ascii=False) + "\n")
        f.flush()
        self._recording_active = True
        self._recording_id = rec_id
        self._recording_path = path
        self._recording_file = f
        self._recording_frames = 0
        self._recording_started_ts = time.monotonic()
        self._recording_last_snap_ts = 0.0
        self._recording_snap_count = 0
        self._save_recording_snapshot("start")
        logger.info("Started telemetry recording %s -> %s", rec_id, path)
        return self.recording_status()

    def stop_recording(self) -> dict[str, Any]:
        if not self._recording_active:
            return self.recording_status()
        self._recording_active = False
        duration = round(max(0.0, time.monotonic() - self._recording_started_ts), 1)
        if self._recording_file is not None:
            try:
                self._recording_file.flush()
                self._recording_file.close()
            except Exception:
                pass
            self._recording_file = None
        self._save_recording_snapshot("end")
        if self._recording_path is not None and self._recording_path.exists():
            self._last_recorded_file = self._recording_path.name
            latest = self._recording_dir / "latest.jsonl"
            try:
                latest.write_bytes(self._recording_path.read_bytes())
            except Exception:
                pass
        logger.info(
            "Stopped telemetry recording %s (%d frames, %.1fs)",
            self._recording_id,
            self._recording_frames,
            duration,
        )
        return {
            "active": False,
            "id": self._recording_id,
            "frames": self._recording_frames,
            "duration_s": duration,
            "last_file": self._last_recorded_file,
        }

    def read_latest_recording(self) -> tuple[bytes | None, str]:
        target = None
        if self._last_recorded_file:
            candidate = self._recording_dir / self._last_recorded_file
            if candidate.exists():
                target = candidate
        if target is None and (self._recording_dir / "latest.jsonl").exists():
            target = self._recording_dir / "latest.jsonl"
        if target is None and self._recording_dir.exists():
            files = sorted(
                (p for p in self._recording_dir.glob("rec-*.jsonl")),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if files:
                target = files[0]
        if target is None:
            return None, ""
        return target.read_bytes(), target.name

    def _record_tick(self, now: float) -> None:
        if not self._recording_active or self._recording_file is None:
            return
        if self._recording_frames >= 5000:
            self.stop_recording()
            return
        slots = self._fleet.all_slots()
        cars_data = {
            cid: {
                "online": s.online,
                "claimed_by": s.claimed_by,
                "score": s.score,
                "penalty_state": s.penalty_state,
                "last_motion": [round(s.last_motion[0], 3), round(s.last_motion[1], 3)],
                "pose": {
                    "x": round(s.pose.x, 4),
                    "y": round(s.pose.y, 4),
                    "yaw_deg": round(s.pose.yaw_deg, 2),
                    "visible": s.pose.visible,
                },
            }
            for cid, s in slots.items()
        }
        raw_dets = [
            {
                "type": d.trash_type,
                "x": round(d.x, 4),
                "y": round(d.y, 4),
                "area_px": round(d.area_px, 1),
                "zone": d.zone,
                "center_zone": self._detector.locate_zone(d.x, d.y),
                "pts": d.potential_points,
            }
            for d in self._latest_trash
        ]
        tracked = [
            {
                "uid": tr.uid,
                "type": tr.trash_type,
                "x": round(tr.x, 4),
                "y": round(tr.y, 4),
                "zone": tr.zone,
                "scored": tr.scored,
                "last_pusher": tr.last_pusher,
                "push_dist": {k: round(v, 4) for k, v in tr.push_distance_by_car.items()},
                "entered_from_outside": tr.entered_from_outside,
                "pre_existing_in_zone": tr.pre_existing_in_zone,
                "settled_for_s": round(now - tr.settled_since, 3) if tr.settled_since is not None else None,
                "nearby": sorted(tr.nearby),
                "car_dists": {
                    cid: round(self._body_distance(s.pose, tr), 4)
                    for cid, s in slots.items()
                    if s.pose.visible
                },
            }
            for tr in self._tracked_trash.values()
            if tr.last_seen_ts == getattr(self, "_last_trash_ts", None) or not tr.scored
        ]
        record = {
            "type": "frame",
            "frame": self._recording_frames,
            "t": round(time.time(), 3),
            "elapsed_s": round(self.match_elapsed_s, 3),
            "match_state": self.match_state,
            "scores": dict(self.scores),
            "cars": cars_data,
            "raw_detections": raw_dets,
            "tracked_trash": tracked,
        }
        try:
            self._recording_file.write(json.dumps(record, ensure_ascii=False) + "\n")
            self._recording_frames += 1
            if self._recording_frames % 15 == 0:
                self._recording_file.flush()
            if now - self._recording_last_snap_ts >= 3.0 and self._recording_snap_count < 20:
                self._recording_snap_count += 1
                self._recording_last_snap_ts = now
                self._save_recording_snapshot(f"t{self._recording_snap_count:02d}")
        except Exception as exc:
            logger.warning("Recording write failed: %s", exc)
            self.stop_recording()

    def _read_camera_frame(self) -> Any:
        with self._camera_lock:
            if not self._camera_enabled:
                return None
            return self._camera.read()

    def _set_camera_enabled_sync(self, enabled: bool) -> dict[str, Any]:
        with self._camera_lock:
            if enabled == self._camera_enabled:
                return {"enabled": self._camera_enabled, "error": self._camera_error}
            if not enabled:
                self._camera_enabled = False
                self._camera_error = ""
                try:
                    self._camera.stop()
                except Exception as exc:
                    self._camera_error = str(exc)
                    logger.warning("Failed to stop engine camera: %s", exc)
                self._latest_frame_bgr = None
                self._latest_frame_ts = 0.0
                self._frame_fps = 0.0
                self._latest_trash = []
                for slot in self._fleet.all_slots().values():
                    slot.pose.visible = False
                logger.info("Engine camera disabled and released")
                return {"enabled": False, "error": self._camera_error}

            self._camera_error = ""
            try:
                self._camera.start()
            except Exception as exc:
                self._camera_enabled = False
                self._camera_error = str(exc)
                logger.warning("Failed to start engine camera: %s", exc)
                return {"enabled": False, "error": self._camera_error}
            self._camera_enabled = True
            logger.info("Engine camera enabled")
            return {"enabled": True, "error": ""}

    async def set_camera_enabled(self, enabled: bool) -> dict[str, Any]:
        """Enable or release the primary GameEngine camera without blocking the event loop."""
        return await asyncio.to_thread(self._set_camera_enabled_sync, bool(enabled))

    def latest_frame_jpeg(self, overlay: bool = False) -> tuple[bytes | None, dict[str, Any]]:
        import cv2

        meta = self.vision_snapshot()
        if not self._camera_enabled:
            meta["detail"] = "主控摄像头已关闭（已释放设备占用）"
            return None, meta
        frame = self._latest_frame_bgr
        if frame is None:
            return None, meta
        img = frame.copy() if overlay else frame
        if overlay:
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            corners, ids = self._tracker._detect(gray)
            if ids is not None and len(corners) > 0:
                cv2.aruco.drawDetectedMarkers(img, corners, ids)
            cal_txt = "CAL: OK" if self._tracker.calibrated else "CAL: WAIT"
            cal_col = (60, 230, 120) if self._tracker.calibrated else (40, 180, 255)
            cv2.putText(
                img,
                f"{cal_txt} | Trash:{len(self._latest_trash)} | FPS:{self._frame_fps:.1f}",
                (14, 30),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                cal_col,
                2,
            )
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 82])
        if not ok:
            return None, meta
        return buf.tobytes(), meta

    def _spawn_bg(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)

        def done(t):
            self._bg_tasks.discard(t)
            if not t.cancelled() and t.exception():
                logger.error("Background game operation failed: %s", t.exception())

        task.add_done_callback(done)

    def configure_mode(self, mode: str) -> None:
        if mode == "open":
            self._fleet.set_open_play(True)
            return
        presets: dict[str, list[CarRole]] = {
            "2p2ai": ["player", "player", "ai_safe", "ai_risky"],
            "3p1ai": ["player", "player", "player", "ai_risky"],
            "4p0ai": ["player"] * 4,
        }
        if mode not in presets:
            raise ValueError("Unknown four-car match mode")
        self._fleet.set_open_play(False)
        for cid, role in zip(self._config.cars, presets[mode]):
            self._fleet.set_role(cid, role)

    async def _lock_all(self) -> None:
        await self._fleet.send_estop_all()

    async def _unlock_active(self) -> None:
        self._fleet.resume_penalty_clock()
        for cid, slot in self._fleet.all_slots().items():
            await self._fleet.set_locked(cid, slot.penalty_state in ("PENALTY", "ELIMINATED"))

    async def start_match(self, mode: str | None = None) -> None:
        if (
            self._starting
            or self.arm_busy
            or self.match_state not in ("idle", "finished")
        ):
            raise ValueError("Reset or finish the current match before starting")
        self._starting = True
        try:
            if mode:
                self.configure_mode(mode)
            epoch = self._epoch + 1
            await self.reset_match()
            if self.match_state != "preparing" or epoch != self._epoch:
                return
            success = await self._spawn_batch(self._config.game.initial_per_type)
            if not success or epoch != self._epoch:
                return
            self.match_state = "running"
            self._last_tick_ts = time.monotonic()
            await self._unlock_active()
            for cid in self._fleet.all_slots():
                await self._fleet.send_game_event(
                    cid, "playing", message="GO! Blue Cycle!"
                )
            await self._dog_bridge.react("welcome")
        finally:
            self._starting = False

    async def pause_match(self) -> None:
        if self.match_state in ("running", "preparing") or (
            self.match_state == "paused" and self.arm_busy
        ):
            self._epoch += 1
            self.match_state = "paused"
            self._fleet.pause_penalty_clock()
            if self.arm_busy:
                self.last_error = "Placement interrupted; confirm arm standby and reset before restarting"
            await self._lock_all()

    async def resume_match(self) -> None:
        if self.match_state == "paused" and not self.arm_busy and not self.last_error:
            self.match_state = "running"
            self._last_tick_ts = time.monotonic()
            # Pauses never count as the continuous 1.5-second scoring window.
            for tr in self._tracked_trash.values():
                tr.settled_since = None
            if self._demo_mode:
                self._fleet.enable_pregame_drive()
            await self._unlock_active()

    async def reset_match(self) -> None:
        if self.arm_busy:
            raise ValueError("Wait for the arm to return to standby before resetting")
        self._epoch += 1
        epoch = self._epoch
        if self._demo_mode and not self._starting:
            self.match_state = "running"
        else:
            self.match_state = "preparing" if self._starting else "idle"
        self._arm_bridge.reset_show_estop()
        self.match_elapsed_s = 0.0
        self.match_remaining_s = 0.0 if self._demo_mode else self._config.game.duration_s
        self.scores = {"A": 0, "B": 0, "C": 0, "total": 0}
        self.recycled_counts = dict.fromkeys(self._config.trash_types, 0)
        self._tracked_trash.clear()
        self._latest_trash.clear()
        self._next_trash_uid = 1
        self._scored_event_ids.clear()
        self._scored_records.clear()
        self._spawn_40s_done = self._spawn_70s_done = False
        self.last_error = ""
        self._fleet.reset_match_stats()
        if self._demo_mode and not self._starting:
            self._field_stopped = False
            if self._demo_mode:
                self._fleet.enable_pregame_drive()
            await self._unlock_active()
        else:
            await self._lock_all()
        for cid in self._fleet.all_slots():
            await self._fleet.send_command(cid, {"type": "speed", "coeff": 1.0})
            await self._fleet.send_command(cid, {"type": "light", "mode": 2})
        if (self.match_state == "idle" or self._demo_mode) and epoch == self._epoch:
            self._fleet.enable_pregame_drive()

    async def finish_match(self) -> None:
        self._epoch += 1
        self.match_state = "finished"
        self._fleet.pause_penalty_clock()
        await self._lock_all()
        winners = ", ".join(r["car_id"] for r in self._leaderboard() if r["rank"] == 1)
        for cid in self._fleet.all_slots():
            await self._fleet.send_game_event(
                cid, "victory", message=f"Winner: {winners}"
            )
        self._spawn_bg(
            self._dog_bridge.react(
                "victory", text=f"比赛结束，恭喜{winners}获得第一名！"
            )
        )

    async def handle_match_command(self, raw: dict[str, Any]) -> dict[str, Any]:
        cmd = str(raw.get("type", ""))
        try:
            if cmd == "match_start":
                await self.start_match(str(raw.get("mode", self._config.game.default_mode)))
            elif cmd == "player_start":
                if self._demo_mode and self.match_state == "running" and not self._field_stopped:
                    return {
                        "type": "match_ack",
                        "ok": True,
                        "cmd": cmd,
                        "match_state": self.match_state,
                        "message": "",
                    }
                if self._field_stopped or (self.match_state == "idle" and not self._fleet.practice_enabled):
                    raise ValueError("场地已停止，请裁判复位")
                if self.match_state not in ("idle", "finished") or self._starting:
                    raise ValueError("比赛已开始或正在准备")
                # Keep every boarded seat when starting from the shared player lobby.
                await self.start_match("open")
            elif cmd == "captain_boarded":
                if self.match_state == "finished" and not self._field_stopped:
                    await self.reset_match()
            elif cmd in ("match_pause", "estop_all"):
                if cmd == "estop_all":
                    self._field_stopped = True
                if self.match_state == "idle":
                    self._epoch += 1
                await self.pause_match()
                await self._lock_all()
                if cmd == "estop_all":
                    await self._arm_bridge.estop_all()
            elif cmd == "match_resume":
                self._field_stopped = False
                await self.resume_match()
            elif cmd == "match_reset":
                await self.reset_match()
                self._field_stopped = False
            elif cmd == "match_finish":
                await self.finish_match()
            elif cmd == "arm_spawn":
                if self.match_state != "paused" or self.arm_busy:
                    raise ValueError("Pause before manual arm placement")
                await self._spawn_batch(1)
            elif cmd == "set_game_params":
                if self.match_state not in ("idle", "finished"):
                    raise ValueError("Parameters can only change outside a match")
                seconds = float(raw["duration_s"])
                if not 10 <= seconds <= 600:
                    raise ValueError("duration_s must be between 10 and 600")
                self._config.game.duration_s = self.match_remaining_s = seconds
            elif cmd == "set_car_role":
                role, car_id = raw.get("role"), str(raw.get("car_id", "")).upper()
                if self.match_state not in ("idle", "finished") or role not in (
                    "player",
                    "ai_safe",
                    "ai_risky",
                ):
                    raise ValueError("Change player/AI roles outside a match")
                if not self._fleet.set_role(car_id, role):
                    raise ValueError("Unknown car")
            else:
                raise ValueError("Unknown match command")
            return {
                "type": "match_ack",
                "ok": not bool(self.last_error),
                "cmd": cmd,
                "match_state": self.match_state,
                "message": self.last_error,
            }
        except (ValueError, KeyError) as exc:
            return {
                "type": "match_ack",
                "ok": False,
                "cmd": cmd,
                "message": str(exc),
                "match_state": self.match_state,
            }

    async def _spawn_batch(self, per_type: int) -> bool:
        if self.arm_busy:
            return False
        epoch, previous = self._epoch, self.match_state
        self.arm_busy = True
        if previous == "running":
            self._fleet.pause_penalty_clock()
            self.match_state = "preparing"
        await self._lock_all()
        try:
            if self._config.game.manual_trash_setup:
                return True
            if not self._arm_bridge.snapshot().get("piper_x", {}).get("online"):
                raise ValueError(
                    "PiPER-X offline; use manual_trash_setup only after placing props manually"
                )
            if self._config.arms.swept_rect is None:
                raise ValueError(
                    "Calibrate the arm swept_rect and safe_drop_points first"
                )
            x0, y0, x1, y1 = self._config.arms.swept_rect
            occupied = [
                (s.pose.x, s.pose.y)
                for s in self._fleet.all_slots().values()
                if s.pose.visible
            ]
            if any(
                s.online and not s.pose.visible
                for s in self._fleet.all_slots().values()
            ):
                raise ValueError(
                    "A connected car is not visible; arm placement deferred"
                )
            margin = self._config.penalty.car_size_m / math.sqrt(2)
            if any(
                x0 - margin <= x <= x1 + margin and y0 - margin <= y <= y1 + margin
                for x, y in occupied
            ):
                raise ValueError("Vehicle in arm swept area; placement deferred")
            occupied += [(t.x, t.y) for t in self._latest_trash]
            items = list(self._config.trash_types) * per_type
            self._rng.shuffle(items)
            for trash_type in items:
                if epoch != self._epoch:
                    break
                x, y = self._detector.sample_safe_drop_point(occupied, self._rng)
                result = await self._arm_bridge.dispatch_task(
                    "piper_x",
                    "spawn_trash",
                    {
                        "trash_type": trash_type,
                        "target_pose": {"x": x, "y": y, "z": 0.05},
                    },
                    timeout_s=10,
                )
                if result.status != "succeeded":
                    raise ValueError(f"Arm placement failed: {result.status}")
                occupied.append((x, y))
            if epoch != self._epoch:
                self.last_error = "Placement interrupted; confirm arm standby and reset before restarting"
                return False
            result = await self._arm_bridge.dispatch_task(
                "piper_x", "home", {}, timeout_s=10
            )
            if result.status != "succeeded":
                raise ValueError("Arm did not confirm safe standby")
            return epoch == self._epoch
        except asyncio.CancelledError:
            self.match_state = "paused"
            self.last_error = (
                "Arm placement interrupted; verify hardware before restarting"
            )
            raise
        except ValueError as exc:
            self.last_error = str(exc)
            if self.match_state != "finished":
                self.match_state = "paused"
            logger.warning("Arm placement stopped: %s", exc)
            return False
        finally:
            self.arm_busy = False
            if previous == "running" and epoch == self._epoch and not self.last_error:
                self.match_state = "running"
                self._last_tick_ts = time.monotonic()
                for tr in self._tracked_trash.values():
                    tr.settled_since = None
                await self._unlock_active()

    def _leaderboard(self) -> list[dict[str, Any]]:
        rows = [
            {
                "car_id": cid,
                "role": s.role,
                "score": s.score,
                "foam": s.foam_count,
                "bottle_cap": s.bottle_cap_count,
                "fishing_net": s.fishing_net_count,
                "total_items": s.foam_count + s.bottle_cap_count + s.fishing_net_count,
                "penalty_state": s.penalty_state,
                "penalty_count": s.penalty_count,
                "online": s.online,
            }
            for cid, s in self._fleet.all_slots().items()
        ]
        rows.sort(key=lambda r: (r["score"], r["total_items"]), reverse=True)
        prev, rank = None, 0
        for idx, row in enumerate(rows, 1):
            key = row["score"], row["total_items"]
            if key != prev:
                rank = idx
            row["rank"], prev = rank, key
        return rows

    def build_arena_state(self, bound_car: str | None = None) -> dict[str, Any]:
        return {
            "type": "arena_state",
            "protocol_version": 2,
            "ts": round(time.time(), 3),
            "match_state": self.match_state,
            "continuous_demo": self._demo_mode,
            "elapsed_s": round(self.match_elapsed_s, 1),
            "remaining_s": round(self.match_remaining_s, 1),
            "scores": dict(self.scores),
            "recycled_counts": dict(self.recycled_counts),
            "leaderboard": self._leaderboard(),
            "bound_car": bound_car,
            "lobby": self._fleet.lobby(),
            "cars": self._fleet.snapshot(),
            "arms": self._arm_bridge.snapshot(),
            "dog": self._dog_bridge.snapshot(),
            "arm_busy": self.arm_busy,
            "last_error": self.last_error,
            "trash_count": len(self._latest_trash),
            "recording": self.recording_status(),
            "trash_items": [
                {
                    "uid": t.uid,
                    "type": t.trash_type,
                    "x": t.x,
                    "y": t.y,
                    "zone": t.zone,
                    "potential_points": self._detector.zone_score(t.trash_type, t.zone),
                    "last_pusher": t.last_pusher,
                    "scored": t.scored,
                }
                for t in self._tracked_trash.values()
                if t.last_seen_ts == getattr(self, "_last_trash_ts", None)
            ],
        }

    async def _update_penalties(self, now: float, *, practice: bool = False) -> None:
        p = self._config.penalty
        for cid, slot in self._fleet.all_slots().items():
            if practice and (not slot.claimed_by or not slot.online):
                continue
            if slot.penalty_state == "ELIMINATED":
                continue
            if slot.penalty_state == "PENALTY":
                if now < slot.penalty_until_ts:
                    continue
                slot.penalty_until_ts = now + p.immunity_s
                await self._fleet.apply_penalty_state(cid, "IMMUNE")
            inside = slot.pose.visible and self._detector.danger_overlap_ratio(
                slot.pose.x, slot.pose.y, yaw_deg=slot.pose.yaw_deg
            ) + 1e-6 >= p.area_threshold
            if not inside:
                slot.danger_enter_ts = None
            elif slot.danger_enter_ts is None:
                slot.danger_enter_ts = now
            if slot.penalty_state == "IMMUNE" and now < slot.penalty_until_ts:
                continue
            if inside and now - slot.danger_enter_ts + 1e-8 >= p.debounce_s:
                slot.danger_enter_ts = None
                if not practice:
                    slot.penalty_count += 1
                slot.penalty_until_ts = now + p.penalty_duration_s
                next_state = (
                    "PENALTY"
                    if (practice or self._demo_mode or slot.penalty_count < 3)
                    else "ELIMINATED"
                )
                await self._fleet.apply_penalty_state(cid, next_state)
            elif slot.penalty_state == "IMMUNE":
                slot.penalty_until_ts = 0.0
                await self._fleet.apply_penalty_state(cid, "NORMAL")

    def _body_distance(self, pose, trash) -> float:
        angle = math.radians(pose.yaw_deg)
        dx, dy = trash.x - pose.x, trash.y - pose.y
        u, v = (
            dx * math.cos(angle) + dy * math.sin(angle),
            -dx * math.sin(angle) + dy * math.cos(angle),
        )
        half = self._config.penalty.car_size_m / 2
        a, b = abs(u) - half, abs(v) - half
        return math.hypot(max(0, a), max(0, b)) + min(0, max(a, b))

    def _match_tracked_trash(
        self,
        det: TrashItem,
        det_zone: str | None,
        unmatched: set[str],
    ) -> str | None:
        # 1. Normal nearest match for active (unscored) items within 0.13 m.
        unscored_candidates = [
            (math.hypot(t.x - det.x, t.y - det.y), uid)
            for uid in unmatched
            if not (t := self._tracked_trash[uid]).scored and t.trash_type == det.trash_type
        ]
        dist, uid = min(unscored_candidates, default=(math.inf, ""))
        if dist < 0.13:
            return uid

        # 2. Anti-replay match for already-scored items: wider 0.25 m radius,
        # or missing scored item of the same type last scored in the same zone.
        scored_candidates = [
            (math.hypot(t.x - det.x, t.y - det.y), uid)
            for uid in unmatched
            if (t := self._tracked_trash[uid]).scored and t.trash_type == det.trash_type
        ]
        sdist, suid = min(scored_candidates, default=(math.inf, ""))
        if sdist < 0.25:
            return suid
        if det_zone is not None:
            same_zone = [
                (math.hypot(t.x - det.x, t.y - det.y), uid)
                for uid in unmatched
                if (t := self._tracked_trash[uid]).scored
                and t.trash_type == det.trash_type
                and t.scored_zone == det_zone
            ]
            if same_zone:
                return min(same_zone)[1]
        return None

    async def _update_trash_and_scoring(self, now: float) -> None:
        self._last_trash_ts = now
        unmatched = set(self._tracked_trash)
        moved_step: dict[str, float] = {}
        slots = self._fleet.all_slots()
        jitter_m = self._config.game.move_jitter_m
        min_push_m = self._config.game.min_push_distance_m

        for det in self._latest_trash:
            if any(s.pose.visible and self._body_distance(s.pose, det) < -0.006 for s in slots.values()):
                continue
            det_zone = (
                self._detector.locate_zone(det.x, det.y)
                if self._demo_mode
                else self._detector.locate_footprint_zone(det.footprint, det.x, det.y)
            )
            uid = self._match_tracked_trash(det, det_zone, unmatched)
            if uid is not None:
                unmatched.remove(uid)
                tr = self._tracked_trash[uid]
                prev_zone = tr.zone
                if now - tr.last_seen_ts > (0.4 if self._demo_mode else 0.3):
                    tr.settled_since = None
                step_dist = math.hypot(det.x - tr.anchor_x, det.y - tr.anchor_y)
                if step_dist > jitter_m:
                    shimmer = (
                        self._demo_mode
                        and step_dist <= 0.03
                        and prev_zone is not None
                        and det_zone == prev_zone
                        and self._detector.zone_score(tr.trash_type, det_zone) > 0
                        and not any(
                            s.pose.visible and self._body_distance(s.pose, det) <= 0.06
                            for s in slots.values()
                        )
                    )
                    if not shimmer:
                        moved_step[uid] = step_dist
                        tr.last_moved_ts, tr.anchor_x, tr.anchor_y = now, det.x, det.y
                tr.x, tr.y, tr.last_seen_ts = det.x, det.y, now
                tr.footprint = det.footprint
                tr.zone = det_zone
                if tr.zone is None and not tr.pre_existing_in_zone:
                    tr.entered_from_outside = True
            else:
                uid = f"T{self._next_trash_uid}"
                self._next_trash_uid += 1
                in_zone_at_start = det_zone is not None
                tr = TrackedTrash(
                    uid,
                    det.trash_type,
                    det.x,
                    det.y,
                    zone=det_zone,
                    footprint=det.footprint,
                    last_moved_ts=now,
                    last_seen_ts=now,
                    anchor_x=det.x,
                    anchor_y=det.y,
                    entered_from_outside=not in_zone_at_start,
                    pre_existing_in_zone=in_zone_at_start,
                )
                self._tracked_trash[uid] = tr
        # Keep settled/scored identities throughout the match, including short occlusions.
        for uid in unmatched:
            tr = self._tracked_trash[uid]
            if not self._demo_mode or (now - tr.last_seen_ts > 0.4):
                tr.settled_since = None
        for uid, tr in self._tracked_trash.items():
            if tr.scored or tr.last_seen_ts != now:
                continue
            observed = {
                cid: self._body_distance(s.pose, tr)
                for cid, s in slots.items()
                if s.pose.visible
            }
            # A hidden vehicle last seen beside THIS prop makes detachment uncertain.
            tr.nearby.difference_update(observed)
            tr.nearby.update(cid for cid, d in observed.items() if d <= 0.06)
            push_radius = 0.055 if self._demo_mode else 0.025
            detach_radius = 0.035 if self._demo_mode else 0.025
            pushers = [cid for cid, d in observed.items() if d <= push_radius]
            contacts = [cid for cid, d in observed.items() if d <= detach_radius]
            step_dist = moved_step.get(uid, 0.0)
            if not self._demo_mode and (contacts or step_dist > 0.0):
                tr.settled_since = None
            if len(pushers) > 1:
                tr.last_pusher = ""  # ambiguous until a later unambiguous moving push
                tr.push_distance_by_car.clear()
            elif step_dist > 0.0 and len(pushers) == 1:
                cid = pushers[0]
                if slots[cid].penalty_state in ("NORMAL", "IMMUNE"):
                    pushed = tr.push_distance_by_car.get(cid, 0.0) + step_dist
                    tr.push_distance_by_car[cid] = pushed
                    if pushed + 1e-8 >= min_push_m:
                        tr.last_pusher = cid
                else:
                    tr.last_pusher = ""
                    tr.push_distance_by_car.pop(cid, None)
            elif step_dist > 0.0 and not pushers:
                # External motion cannot acquire a new owner; previous valid pushing identity remains.
                pass

            pts = self._detector.zone_score(tr.trash_type, tr.zone)
            origin_ok = (
                not self._config.game.require_origin_outside_zone
                or (tr.entered_from_outside and not tr.pre_existing_in_zone)
            )
            if self._demo_mode:
                if not pts or not origin_ok:
                    tr.settled_since = None
                    continue
                if tr.settled_since is None:
                    tr.settled_since = now
                if now - tr.settled_since + 1e-8 < 0.2:
                    continue
                owner = slots.get(tr.last_pusher)
                if owner is None or owner.penalty_state not in ("NORMAL", "IMMUNE"):
                    owner = self._resolve_demo_owner(tr, observed, slots)
                if owner is None:
                    continue
                pusher_id = owner.car_id
            else:
                owner = slots.get(tr.last_pusher)
                if (
                    not pts
                    or not origin_ok
                    or contacts
                    or step_dist > 0.0
                    or owner is None
                    or owner.penalty_state not in ("NORMAL", "IMMUNE")
                    or not owner.pose.visible
                    or any(cid not in observed for cid in tr.nearby)
                    or any(s.online and not s.pose.visible for s in slots.values())
                ):
                    tr.settled_since = None
                    continue
                if tr.settled_since is None:
                    tr.settled_since = now
                if now - tr.settled_since + 1e-8 < self._config.game.score_settle_s:
                    continue
                pusher_id = tr.last_pusher

            event_id = f"{self._epoch}:{tr.uid}:{tr.zone}"
            if event_id in self._scored_event_ids:
                tr.scored = True
                continue
            self._scored_event_ids.add(event_id)
            tr.scored = True
            tr.scored_ts = now
            tr.scored_zone = tr.zone
            owner.score += pts
            attr = f"{tr.trash_type}_count"
            setattr(owner, attr, getattr(owner, attr) + 1)
            tier = self._config.arena.zones[tr.zone].label
            self.scores[tier] += pts
            self.scores["total"] += pts
            self.recycled_counts[tr.trash_type] += 1
            award = {"id": tr.uid, "trash_type": tr.trash_type, "zone": tr.zone, "points": pts}
            owner.recycle_awards.append(award)
            del owner.recycle_awards[:-16]
            self._scored_records.append({**award, "event_id": event_id, "car_id": pusher_id})
            self._spawn_bg(self._dog_bridge.legacy_recycle(pusher_id, tier, pts))
            self._spawn_bg(
                self._fleet.send_game_event(
                    pusher_id, "scored", message=f"+{pts} ({tier})"
                )
            )

    @staticmethod
    def _resolve_demo_owner(
        tr: TrackedTrash, observed: dict[str, float], slots: dict[str, Any]
    ) -> Any:
        valid = [s for s in slots.values() if s.penalty_state in ("NORMAL", "IMMUNE")]
        if tr.push_distance_by_car:
            for cid, _ in sorted(tr.push_distance_by_car.items(), key=lambda kv: kv[1], reverse=True):
                slot = slots.get(cid)
                if slot and slot.penalty_state in ("NORMAL", "IMMUNE"):
                    return slot
        for cid, _ in sorted(observed.items(), key=lambda kv: kv[1]):
            slot = slots.get(cid)
            if slot and slot.penalty_state in ("NORMAL", "IMMUNE"):
                return slot
        claimed = next((s for s in valid if s.online and s.claimed_by), None)
        if claimed is not None:
            return claimed
        online = next((s for s in valid if s.online), None)
        return online or (valid[0] if valid else next(iter(slots.values()), None))

    async def trigger_arm_sort(
        self, arm_id: str, trash_type: str, target_zone: str
    ) -> None:
        # Diagnostic arm completion is not a player push and never awards score.
        if not self._detector.zone_score(trash_type, target_zone):
            raise ValueError("Trash category does not match zone")
        await self._arm_bridge.dispatch_task(
            arm_id,
            "sort_trash",
            {"trash_type": trash_type, "target_zone": target_zone},
            timeout_s=15,
        )

    def _smooth_ai_motion(
        self,
        cid: str,
        slot: Any,
        ax: float,
        ay: float,
        now: float,
    ) -> tuple[float, float]:
        if not self._demo_mode:
            return ax, ay
        if ax == 0.0 and ay == 0.0:
            self._ai_progress.pop(cid, None)
            return 0.0, 0.0
        px, py, since, unstick_until = self._ai_progress.get(
            cid, (slot.pose.x, slot.pose.y, now, 0.0)
        )
        if now < unstick_until:
            return -0.35, -0.45
        if math.hypot(slot.pose.x - px, slot.pose.y - py) >= 0.025:
            px, py, since = slot.pose.x, slot.pose.y, now
        elif abs(ay) > 0.15 and (now - since) > 2.4:
            self._ai_progress[cid] = (slot.pose.x, slot.pose.y, now, now + 0.7)
            self._patrols.pop(cid, None)
            return -0.35, -0.45
        self._ai_progress[cid] = (px, py, since, 0.0)

        prev_x, prev_y = slot.last_motion
        sx = prev_x + max(-0.30, min(0.30, ax - prev_x))
        sy = prev_y + max(-0.25, min(0.25, ay - prev_y))
        return round(sx, 2), round(sy, 2)

    async def _drive_ai(self, now: float) -> None:
        # Planning runs off the event loop so camera/scoring/estop stay responsive.
        # At most one outstanding decision per car; discard results from an old
        # match, penalty state, or materially changed vehicle pose.
        for cid, slot in self._fleet.all_slots().items():
            pending = self._ai_pending.get(cid)
            role = slot.control_role
            if role == "player" or not slot.online or slot.penalty_state == "ELIMINATED":
                self._patrols.pop(cid, None)
                self._ai_progress.pop(cid, None)
                if pending is not None:
                    task = self._ai_pending.pop(cid)[0]
                    if task.done() and not task.cancelled():
                        task.exception()
                    else:
                        task.cancel()
                continue
            if pending and pending[0].done():
                task, epoch, control_epoch, origin, penalty, started = self._ai_pending.pop(cid)
                try:
                    ax, ay = task.result()
                except Exception as exc:
                    logger.warning("AI decision failed for %s: %s", cid, exc)
                    ax, ay = 0.0, 0.0
                yaw_change = abs((slot.pose.yaw_deg - origin.yaw_deg + 180) % 360 - 180)
                fresh = (
                    epoch == self._epoch
                    and control_epoch == slot.control_epoch
                    and penalty == slot.penalty_state
                    and slot.pose.visible
                    and now - started <= 1.0
                    and math.hypot(slot.pose.x - origin.x, slot.pose.y - origin.y)
                    <= 0.08
                    and yaw_change <= 35
                )
                if self.match_state == "running":
                    if fresh:
                        out_x, out_y = self._smooth_ai_motion(cid, slot, ax, ay, now)
                    else:
                        out_x, out_y = 0.0, 0.0
                    await self._fleet.send_move(cid, out_x, out_y, source="ai_bot")
            if self.match_state != "running":
                continue
            if not slot.pose.visible:
                self._patrols.pop(cid, None)
                self._ai_progress.pop(cid, None)
                stale = self._ai_pending.pop(cid, None)
                if stale is not None:
                    stale[0].cancel()
                if slot.last_motion != (0.0, 0.0):
                    await self._fleet.send_stop(cid)
                continue
            cadence = 0.15 if self._demo_mode else 0.25
            if cid in self._ai_pending or now - self._ai_requested.get(cid, 0) < cadence:
                continue
            occupied = [
                (s.pose.x, s.pose.y)
                for other, s in self._fleet.all_slots().items()
                if other != cid and s.pose.visible
            ]
            trash = [
                TrashItem(t.trash_type, t.x, t.y, 0, t.zone)
                for t in self._tracked_trash.values()
                if not t.scored and t.last_seen_ts == self._last_trash_ts
            ]
            origin = slot.pose.model_copy(deep=True)
            patrol = None
            settings = self._config.cars[cid].patrol
            if settings is not None or self._demo_mode:
                session = self._patrols.get(cid)
                if session is None or session[:2] != (self._epoch, slot.control_epoch):
                    patrol_cfg = settings or PatrolConfig(throttle=0.44)
                    patrol_obj = AreaPatrol(
                        self._ai_bot.patrol_grid,
                        patrol_cfg,
                        cruise_only=(not self._demo_mode and settings is not None),
                    )
                    session = self._epoch, slot.control_epoch, patrol_obj
                    self._patrols[cid] = session
                patrol = session[2]
            remaining_budget = math.inf if self._demo_mode else self.match_remaining_s
            task = asyncio.create_task(
                asyncio.to_thread(
                    self._ai_bot.compute_motion,
                    role,
                    origin,
                    slot.penalty_state,
                    trash,
                    remaining_budget,
                    occupied,
                    patrol,
                )
            )
            self._ai_pending[cid] = (task, self._epoch, slot.control_epoch, origin, slot.penalty_state, now)
            self._ai_requested[cid] = now

    async def run(self, hub: HubWsServer, stop_event: asyncio.Event) -> None:
        loop_dt, bcast_dt = (
            1 / self._config.game.loop_hz,
            1 / self._config.game.state_broadcast_hz,
        )
        last_bcast = 0.0
        while not stop_event.is_set():
            now = time.monotonic()
            pkt = await asyncio.to_thread(self._read_camera_frame)
            if pkt is not None:
                prev_ts = self._latest_frame_ts
                self._latest_frame_bgr = pkt.color_bgr
                self._latest_frame_ts = pkt.timestamp
                self._latest_backend = pkt.backend
                if prev_ts > 0 and pkt.timestamp > prev_ts:
                    inst_fps = 1.0 / max(1e-3, pkt.timestamp - prev_ts)
                    self._frame_fps = inst_fps if self._frame_fps <= 0 else (0.8 * self._frame_fps + 0.2 * inst_fps)
                poses = self._tracker.track(pkt.color_bgr)
                for cid, pose in poses.items():
                    self._fleet.update_pose(cid, pose)
                if self._tracker.calibrated:
                    excl = self._tracker.exclusion_polygons(poses)
                    self._latest_trash = self._detector.detect_trash(
                        pkt.color_bgr, excluded_polys=excl
                    )
                else:
                    self._latest_trash = []
            else:
                self._latest_trash = []
                for slot in self._fleet.all_slots().values():
                    slot.pose.visible = False
            if self.match_state == "idle" and self._fleet.practice_enabled:
                await self._update_penalties(now, practice=True)
            if self.match_state == "running":
                self.match_elapsed_s += max(0, now - self._last_tick_ts)
                self._last_tick_ts = now
                if self._demo_mode:
                    self.match_remaining_s = 0.0
                    await self._update_penalties(now)
                    await self._update_trash_and_scoring(now)
                    if self.match_state == "running":
                        await self._drive_ai(now)
                else:
                    self.match_remaining_s = max(
                        0, self._config.game.duration_s - self.match_elapsed_s
                    )
                    if self.match_remaining_s <= 0:
                        await self.finish_match()
                    else:
                        await self._update_penalties(now)
                        await self._update_trash_and_scoring(now)
                        if (
                            not self._spawn_40s_done
                            and self.match_elapsed_s
                            >= self._config.game.spawn_40s_at_elapsed
                        ):
                            self._spawn_40s_done = True
                            self._spawn_bg(
                                self._spawn_batch(self._config.game.refill_per_type)
                            )
                            await asyncio.sleep(0)
                        if (
                            self._config.game.extra_refill_enabled
                            and not self._spawn_70s_done
                            and self.match_elapsed_s
                            >= self._config.game.spawn_70s_at_elapsed
                        ):
                            self._spawn_70s_done = True
                            if (
                                sum(not t.scored for t in self._tracked_trash.values())
                                <= self._config.game.min_trash_for_70s_refill
                            ):
                                self._spawn_bg(
                                    self._spawn_batch(self._config.game.refill_per_type)
                                )
                                await asyncio.sleep(0)
                        if self.match_state == "running":
                            await self._drive_ai(now)
            await self._fleet.watchdog_tick()
            await self._arm_bridge.sync_game_phase(self.match_state)
            self._record_tick(now)
            if now - last_bcast >= bcast_dt:
                await hub.broadcast_app_state()
                last_bcast = now
            try:
                await asyncio.wait_for(
                    stop_event.wait(),
                    timeout=max(0.005, loop_dt - (time.monotonic() - now)),
                )
            except asyncio.TimeoutError:
                pass
