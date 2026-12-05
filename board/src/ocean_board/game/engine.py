from __future__ import annotations

import asyncio
import logging
import math
import random
import time
from dataclasses import dataclass
from typing import Any

from ocean_board.config import AppConfig, CarRole
from ocean_board.game.ai_bot import AIBotController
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
    multiplier: int = 1
    last_pusher: str = ""
    last_moved_ts: float = 0.0
    in_zone_since_ts: float | None = None
    scored: bool = False
    last_seen_ts: float = 0.0


class GameEngine:
    """《蓝色循环》(Blue Cycle) game engine: 100s match, ABC scoring, whirlpool penalty, arm spawns, 5 cars, dog."""

    def __init__(
        self,
        config: AppConfig,
        camera: CameraBackend,
        fleet: FleetManager,
        arm_bridge: ArmBridge,
        dog_bridge: DogBridge | None = None,
    ) -> None:
        self._config = config
        self._camera = camera
        self._fleet = fleet
        self._arm_bridge = arm_bridge
        self._dog_bridge = dog_bridge or DogBridge(config)
        self._tracker = MarkerTracker(config)
        self._detector = FieldDetector(config)
        self._ai_bot = AIBotController(config)

        self.match_state: str = "idle"  # idle | preparing | running | paused | finished
        self.match_elapsed_s: float = 0.0
        self.match_remaining_s: float = config.game.duration_s
        self._last_tick_ts: float = time.monotonic()

        self.scores: dict[str, int] = {"A": 0, "B": 0, "C": 0, "total": 0}
        self.recycled_counts: dict[str, int] = {"plastic": 0, "net": 0, "bonus": 0}

        self._latest_trash: list[TrashItem] = []
        self._tracked_trash: dict[str, TrackedTrash] = {}
        self._next_trash_uid = 1
        self._spawn_40s_done = False
        self._spawn_70s_done = False
        self._rng = random.Random()
        self._bg_tasks: set[asyncio.Task[None]] = set()

    def _spawn_bg(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    def configure_mode(self, mode: str) -> None:
        presets: dict[str, dict[str, CarRole]] = {
            "2p2ai": {"A1": "player", "A2": "player", "A3": "ai_safe", "A4": "ai_risky", "A5": "ai_current"},
            "3p1ai": {"A1": "player", "A2": "player", "A3": "player", "A4": "ai_risky", "A5": "ai_current"},
            "4p0ai": {"A1": "player", "A2": "player", "A3": "player", "A4": "player", "A5": "ai_current"},
        }
        mapping = presets.get(mode)
        if not mapping:
            return
        for cid, role in mapping.items():
            self._fleet.set_role(cid, role)

    async def start_match(self, mode: str | None = None) -> None:
        if mode:
            self.configure_mode(mode)
        self._fleet.reset_match_stats()
        self.scores = {"A": 0, "B": 0, "C": 0, "total": 0}
        self.recycled_counts = {"plastic": 0, "net": 0, "bonus": 0}
        self._tracked_trash.clear()
        self._spawn_40s_done = False
        self._spawn_70s_done = False
        self.match_elapsed_s = 0.0
        self.match_remaining_s = self._config.game.duration_s
        self.match_state = "preparing"

        # Lock cars during initial PiPER-X spawn, then start countdown
        for cid in self._fleet.all_slots():
            await self._fleet.set_locked(cid, True)
            await self._fleet.send_game_event(cid, "arm_busy", message="Spawning Trash...")

        await self._spawn_batch(plastic=4, net=2)

        for cid, slot in self._fleet.all_slots().items():
            await self._fleet.set_locked(cid, False)
            await self._fleet.send_command(cid, {"type": "light", "mode": 2})
            await self._fleet.send_game_event(
                cid,
                "ai_cruising" if slot.role != "player" else "playing",
                message="GO! Blue Cycle!",
            )

        self.match_state = "running"
        self._last_tick_ts = time.monotonic()
        await self._dog_bridge.react("welcome")

    async def pause_match(self) -> None:
        if self.match_state == "running":
            self.match_state = "paused"
            await self._fleet.send_estop_all()
            for cid in self._fleet.all_slots():
                await self._fleet.set_locked(cid, True)
                await self._fleet.send_game_event(cid, "paused", message="Match Paused")

    async def resume_match(self) -> None:
        if self.match_state == "paused":
            for cid, slot in self._fleet.all_slots().items():
                if slot.penalty_state != "PENALTY":
                    await self._fleet.set_locked(cid, False)
                    await self._fleet.send_game_event(cid, "playing", message="Resumed!")
            self.match_state = "running"
            self._last_tick_ts = time.monotonic()

    async def reset_match(self) -> None:
        self.match_state = "idle"
        self.match_elapsed_s = 0.0
        self.match_remaining_s = self._config.game.duration_s
        self.scores = {"A": 0, "B": 0, "C": 0, "total": 0}
        self.recycled_counts = {"plastic": 0, "net": 0, "bonus": 0}
        self._tracked_trash.clear()
        self._fleet.reset_match_stats()
        await self._fleet.send_estop_all()
        for cid in self._fleet.all_slots():
            await self._fleet.send_command(cid, {"type": "light", "mode": 2})
            await self._fleet.send_game_event(cid, "idle", message="Standby")

    async def handle_match_command(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Dispatch match lifecycle and car role control messages from App or Referee UI."""
        cmd = str(raw.get("type", ""))
        if cmd == "match_start":
            mode = str(raw.get("mode", "")).strip() or None
            await self.start_match(mode=mode)
        elif cmd == "match_pause":
            await self.pause_match()
        elif cmd == "match_resume":
            await self.resume_match()
        elif cmd == "match_reset":
            await self.reset_match()
        elif cmd == "set_car_role":
            car_id = str(raw.get("car_id", "")).strip().upper()
            role = str(raw.get("role", "")).strip()
            if car_id and role in ("player", "ai_safe", "ai_risky", "ai_current"):
                self._fleet.set_role(car_id, role)  # type: ignore[arg-type]
        return {"type": "match_ack", "ok": True, "cmd": cmd, "match_state": self.match_state}

    async def _spawn_batch(self, plastic: int, net: int) -> None:
        occupied = [
            (s.pose.x, s.pose.y) for s in self._fleet.all_slots().values() if s.pose.visible
        ]
        items_to_spawn = ["plastic"] * plastic + ["net"] * net
        self._rng.shuffle(items_to_spawn)
        arm_snap = self._arm_bridge.snapshot().get("piper_x", {})
        if not arm_snap.get("online"):
            return
        for trash_type in items_to_spawn:
            dx, dy = self._detector.sample_safe_drop_point(occupied, self._rng)
            await self._arm_bridge.dispatch_task(
                arm_id="piper_x",
                action="spawn_trash",
                params={"trash_type": trash_type, "target_pose": {"x": dx, "y": dy, "z": 0.05}},
                timeout_s=10.0,
            )

    def _leaderboard(self) -> list[dict[str, Any]]:
        rows = []
        for cid, slot in self._fleet.all_slots().items():
            if slot.role == "ai_current":
                continue
            rows.append(
                {
                    "car_id": cid,
                    "role": slot.role,
                    "score": slot.score,
                    "plastic": slot.plastic_count,
                    "net": slot.net_count,
                    "bonus": slot.bonus_count,
                    "total_items": slot.plastic_count + slot.net_count + slot.bonus_count,
                    "penalty_state": slot.penalty_state,
                    "online": slot.online,
                }
            )
        rows.sort(key=lambda r: (r["score"], r["total_items"]), reverse=True)
        for idx, row in enumerate(rows, start=1):
            row["rank"] = idx
        return rows

    def build_arena_state(self, bound_car: str | None = None) -> dict[str, Any]:
        return {
            "type": "arena_state",
            "ts": round(time.time(), 3),
            "match_state": self.match_state,
            "elapsed_s": round(self.match_elapsed_s, 1),
            "remaining_s": round(self.match_remaining_s, 1),
            "scores": self.scores,
            "recycled_counts": self.recycled_counts,
            "leaderboard": self._leaderboard(),
            "bound_car": bound_car,
            "cars": self._fleet.snapshot(),
            "arms": self._arm_bridge.snapshot(),
            "dog": self._dog_bridge.snapshot(),
            "trash_count": len(self._latest_trash),
            "trash_items": [
                {
                    "uid": t.uid,
                    "type": t.trash_type,
                    "x": t.x,
                    "y": t.y,
                    "zone": t.zone,
                    "multiplier": t.multiplier,
                    "last_pusher": t.last_pusher,
                    "scored": t.scored,
                }
                for t in self._tracked_trash.values()
            ],
        }

    async def _update_penalties(self, now: float) -> None:
        p_cfg = self._config.penalty
        for cid, slot in self._fleet.all_slots().items():
            if not slot.pose.visible:
                continue
            overlap = self._detector.danger_overlap_ratio(slot.pose.x, slot.pose.y, p_cfg.car_size_m)

            if slot.penalty_state == "NORMAL":
                if overlap >= p_cfg.area_threshold:
                    if slot.danger_enter_ts is None:
                        slot.danger_enter_ts = now
                    elif (now - slot.danger_enter_ts) >= p_cfg.debounce_s:
                        slot.penalty_until_ts = now + p_cfg.penalty_duration_s
                        slot.danger_enter_ts = None
                        await self._fleet.apply_penalty_state(cid, "PENALTY")
                        self._spawn_bg(
                            self._dog_bridge.react(
                                "taunt",
                                text=f"{cid}掉进漩涡啦！你行不行呀，不行让我来玩！",
                            )
                        )
                else:
                    slot.danger_enter_ts = None

            elif slot.penalty_state == "PENALTY":
                if now >= slot.penalty_until_ts:
                    slot.safe_exit_ts = None
                    await self._fleet.apply_penalty_state(cid, "RECOVERY")

            elif slot.penalty_state == "RECOVERY":
                if overlap == 0.0:
                    if slot.safe_exit_ts is None:
                        slot.safe_exit_ts = now
                    elif (now - slot.safe_exit_ts) >= p_cfg.exit_confirm_s:
                        slot.safe_exit_ts = None
                        await self._fleet.apply_penalty_state(cid, "NORMAL")
                else:
                    slot.safe_exit_ts = None

    async def _update_trash_and_scoring(self, now: float) -> None:
        # Match detected items against existing tracked items
        unmatched_ids = set(self._tracked_trash.keys())
        for det in self._latest_trash:
            best_uid = None
            best_dist = 0.13
            for uid in unmatched_ids:
                tr = self._tracked_trash[uid]
                if tr.trash_type != det.trash_type:
                    continue
                d = math.hypot(tr.x - det.x, tr.y - det.y)
                if d < best_dist:
                    best_dist = d
                    best_uid = uid

            if best_uid is not None:
                unmatched_ids.remove(best_uid)
                tr = self._tracked_trash[best_uid]
                if math.hypot(det.x - tr.x, det.y - tr.y) > 0.012:
                    tr.last_moved_ts = now
                tr.x, tr.y = det.x, det.y
                tr.zone, tr.multiplier = det.zone, det.multiplier
                tr.last_seen_ts = now
            else:
                uid = f"T{self._next_trash_uid}"
                self._next_trash_uid += 1
                self._tracked_trash[uid] = TrackedTrash(
                    uid=uid,
                    trash_type=det.trash_type,
                    x=det.x,
                    y=det.y,
                    zone=det.zone,
                    multiplier=det.multiplier,
                    last_moved_ts=now,
                    last_seen_ts=now,
                )

        # Prune stale unseen items (keep scored history only briefly or drop after 3s unseen)
        for uid in list(unmatched_ids):
            if (now - self._tracked_trash[uid].last_seen_ts) > 2.5:
                self._tracked_trash.pop(uid, None)

        # Update last_pusher & evaluate 1.5s settled scoring
        slots = self._fleet.all_slots()
        for tr in self._tracked_trash.values():
            if tr.scored:
                continue

            pushing_cars = []
            for cid, slot in slots.items():
                if not slot.pose.visible or slot.role == "ai_current":
                    continue
                if slot.penalty_state != "NORMAL":
                    continue
                if math.hypot(slot.pose.x - tr.x, slot.pose.y - tr.y) <= 0.12:
                    pushing_cars.append(cid)

            if len(pushing_cars) == 1:
                tr.last_pusher = pushing_cars[0]

            in_scoring_zone = tr.zone is not None
            detached = len(pushing_cars) == 0
            settled = (now - tr.last_moved_ts) >= self._config.game.score_settle_s

            if in_scoring_zone and detached and settled and len(pushing_cars) <= 1:
                tr.scored = True
                scorer = tr.last_pusher
                base_pts = (
                    self._config.trash_types[tr.trash_type].base_points
                    if tr.trash_type in self._config.trash_types
                    else 1
                )
                pts = base_pts * tr.multiplier
                tier = tr.zone[0] if tr.zone else "A"
                if tier in ("A", "B", "C"):
                    self.scores[tier] = self.scores.get(tier, 0) + pts
                self.scores["total"] = sum(self.scores[z] for z in ("A", "B", "C"))
                self.recycled_counts[tr.trash_type] = self.recycled_counts.get(tr.trash_type, 0) + 1

                if scorer and scorer in slots:
                    sc_slot = slots[scorer]
                    sc_slot.score += pts
                    if tr.trash_type == "plastic":
                        sc_slot.plastic_count += 1
                    elif tr.trash_type == "net":
                        sc_slot.net_count += 1
                    else:
                        sc_slot.bonus_count += 1
                    self._spawn_bg(
                        self._fleet.send_game_event(scorer, "scored", message=f"+{pts} ({tier}x{tr.multiplier})")
                    )

                event_name = "scored" if tr.multiplier >= 2 or tr.trash_type == "bonus" else "cheer"
                self._spawn_bg(
                    self._dog_bridge.react(
                        event_name,
                        text=f"太棒了！{scorer or '小车'}把垃圾推进{tier}区，加{pts}分！",
                    )
                )

    async def apply_penalty(self, zone: str, points: int = 5, taunt: bool = True) -> None:
        self.scores[zone] = max(0, self.scores.get(zone, 0) - points)
        self.scores["total"] = sum(self.scores[z] for z in ("A", "B", "C"))
        await self._dog_bridge.react("taunt" if taunt else "sad")

    async def trigger_arm_sort(self, arm_id: str, trash_type: str, target_zone: str) -> None:
        res = await self._arm_bridge.dispatch_task(
            arm_id=arm_id,
            action="sort_trash",
            params={"trash_type": trash_type, "target_zone": target_zone},
            timeout_s=15.0,
        )
        if res.status == "succeeded":
            tier = target_zone[0] if target_zone else "A"
            mult = self._config.arena.zones[target_zone].multiplier if target_zone in self._config.arena.zones else 1
            base_pts = (
                self._config.trash_types[trash_type].base_points
                if trash_type in self._config.trash_types
                else 1
            )
            pts = base_pts * mult
            if tier in ("A", "B", "C"):
                self.scores[tier] = self.scores.get(tier, 0) + pts
                self.scores["total"] = sum(self.scores[z] for z in ("A", "B", "C"))
            await self._dog_bridge.react("scored", text=f"太棒了！{tier}区加{pts}分！")
        elif res.status == "failed":
            await self._dog_bridge.react("sad")

    async def run(self, hub: HubWsServer, stop_event: asyncio.Event) -> None:
        loop_dt = 1.0 / max(1.0, self._config.game.loop_hz)
        bcast_dt = 1.0 / max(1.0, self._config.game.state_broadcast_hz)
        last_bcast = 0.0

        while not stop_event.is_set():
            tick_start = time.monotonic()

            pkt = await asyncio.to_thread(self._camera.read)
            if pkt is not None:
                poses = self._tracker.track(pkt.color_bgr)
                for car_id, pose in poses.items():
                    self._fleet.update_pose(car_id, pose)
                self._latest_trash = self._detector.detect_trash(pkt.color_bgr)

            if self.match_state == "running":
                dt = max(0.0, tick_start - self._last_tick_ts)
                self._last_tick_ts = tick_start
                self.match_elapsed_s += dt
                self.match_remaining_s = max(0.0, self._config.game.duration_s - self.match_elapsed_s)

                # Timed PiPER-X spawns at 40s and 70s
                if not self._spawn_40s_done and self.match_elapsed_s >= self._config.game.spawn_40s_at_elapsed:
                    self._spawn_40s_done = True
                    self._spawn_bg(self._spawn_batch(plastic=2, net=1))
                if not self._spawn_70s_done and self.match_elapsed_s >= self._config.game.spawn_70s_at_elapsed:
                    self._spawn_70s_done = True
                    unsorted_cnt = sum(1 for t in self._tracked_trash.values() if not t.scored)
                    if unsorted_cnt <= self._config.game.min_trash_for_70s_refill:
                        self._spawn_bg(self._spawn_batch(plastic=2, net=1))

                await self._update_penalties(tick_start)
                await self._update_trash_and_scoring(tick_start)

                # Drive AI players (ai_safe, ai_risky) & A5 Ocean Current (ai_current)
                for cid, slot in self._fleet.all_slots().items():
                    if slot.online and slot.role != "player":
                        ax, ay = self._ai_bot.compute_motion(
                            slot.role, slot.pose, slot.penalty_state, self._latest_trash
                        )
                        if (ax, ay) != (0.0, 0.0) or slot.last_motion != (0.0, 0.0):
                            await self._fleet.send_move(cid, ax, ay, source="ai_bot")

                if self.match_remaining_s <= 0.0:
                    self.match_state = "finished"
                    await self._fleet.send_estop_all()
                    board = self._leaderboard()
                    winner = board[0]["car_id"] if board else "A1"
                    for cid in self._fleet.all_slots():
                        await self._fleet.set_locked(cid, True)
                        await self._fleet.send_game_event(cid, "victory", message=f"Winner: {winner}!")
                    self._spawn_bg(
                        self._dog_bridge.react("victory", text=f"比赛结束！恭喜{winner}号获得冠军，你们太棒啦！")
                    )

            await self._fleet.watchdog_tick()

            if (tick_start - last_bcast) >= bcast_dt:
                await hub.broadcast_app_state()
                last_bcast = tick_start

            elapsed = time.monotonic() - tick_start
            sleep_for = max(0.005, loop_dt - elapsed)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=sleep_for)
            except asyncio.TimeoutError:
                pass
