from __future__ import annotations

import heapq
import math
import random
import time
from collections import deque
from dataclasses import dataclass

import cv2

from ocean_board.config import AppConfig, CarRole, PatrolConfig
from ocean_board.protocol import CarPoseSnapshot
from ocean_board.vision.field_detector import FieldDetector, TrashItem


@dataclass
class GridPlanner:
    """1 cm A* grid, inflated for a rotating 8 cm car; never returns an unsafe fallback."""

    config: AppConfig
    cell_m: float = 0.01

    def __post_init__(self) -> None:
        a = self.config.arena
        self.cols = int(round(a.width_m / self.cell_m))
        self.rows = int(round(a.height_m / self.cell_m))
        self.margin = (self.config.penalty.car_size_m + self.cell_m) / math.sqrt(2)
        detector = FieldDetector(self.config)
        self.blocked = [[False] * self.cols for _ in range(self.rows)]
        solids = [i.rect for i in a.islands] + [a.arm_zone_rect]
        left, bottom, right, top = a.drive_rect_m or (0, 0, a.width_m, a.height_m)
        for r in range(self.rows):
            for c in range(self.cols):
                x, y = self._to_world(r, c)
                self.blocked[r][c] = (
                    x < left + self.margin
                    or x > right - self.margin
                    or y < max(bottom, a.buoy_y_min) + self.margin
                    or y > min(top, a.buoy_y_max) - self.margin
                    or any(
                        x0 - self.margin <= x <= x1 + self.margin
                        and y0 - self.margin <= y <= y1 + self.margin
                        for x0, y0, x1, y1 in solids
                    )
                    or cv2.pointPolygonTest(detector.whirlpool_polygon, (x, y), True)
                    >= -self.margin
                )

    def _to_cell(self, x, y):
        return int(y / self.cell_m), int(x / self.cell_m)

    def _to_world(self, r, c):
        return (c + 0.5) * self.cell_m, (r + 0.5) * self.cell_m

    def _free(self, cell, occupied=()):
        r, c = cell
        if not (0 <= r < self.rows and 0 <= c < self.cols) or self.blocked[r][c]:
            return False
        x, y = self._to_world(r, c)
        return all(math.hypot(x - ox, y - oy) > 2 * self.margin for ox, oy in occupied)

    def segment_clear(self, start, goal, occupied=()):
        # Walk every crossed grid edge. Fixed-distance sampling can skip a thin
        # corner of an occupied cell even when both sample endpoints are clear.
        row, col = self._to_cell(*start)
        end_row, end_col = self._to_cell(*goal)
        dx, dy = goal[0] - start[0], goal[1] - start[1]
        sc, sr = (1 if dx > 0 else -1), (1 if dy > 0 else -1)
        tx = ((col + (sc > 0)) * self.cell_m - start[0]) / dx if dx else math.inf
        ty = ((row + (sr > 0)) * self.cell_m - start[1]) / dy if dy else math.inf
        while self._free((row, col), occupied):
            if (row, col) == (end_row, end_col):
                return True
            cross_x = tx if col != end_col else math.inf
            cross_y = ty if row != end_row else math.inf
            if abs(cross_x - cross_y) < 1e-10 and (
                not self._free((row, col + sc), occupied)
                or not self._free((row + sr, col), occupied)
            ):
                return False
            if cross_x <= cross_y:
                col += sc
                tx += self.cell_m / abs(dx)
            if cross_y <= cross_x:
                row += sr
                ty += self.cell_m / abs(dy)
        return False

    def plan_path(self, start, goal, occupied=()):
        s, g = self._to_cell(*start), self._to_cell(*goal)
        if not self._free(s, occupied) or not self._free(g, occupied):
            return []
        if s == g:
            return [goal]
        opened = [(0.0, s)]
        parent, costs, closed = {}, {s: 0.0}, set()
        directions = (
            (-1, 0),
            (1, 0),
            (0, -1),
            (0, 1),
            (-1, -1),
            (-1, 1),
            (1, -1),
            (1, 1),
        )
        while opened:
            _, cur = heapq.heappop(opened)
            if cur in closed:
                continue
            closed.add(cur)
            if cur == g:
                path = [goal]
                while cur in parent:
                    path.append(self._to_world(*cur))
                    cur = parent[cur]
                return list(reversed(path))
            r, c = cur
            for dr, dc in directions:
                nxt = (r + dr, c + dc)
                if not self._free(nxt, occupied):
                    continue
                if (
                    dr
                    and dc
                    and (
                        not self._free((r + dr, c), occupied)
                        or not self._free((r, c + dc), occupied)
                    )
                ):
                    continue
                cost = costs[cur] + math.hypot(dr, dc)
                if cost < costs.get(nxt, math.inf):
                    parent[nxt], costs[nxt] = cur, cost
                    heapq.heappush(opened, (cost + math.dist(nxt, g), nxt))
        return []

    def reachable_cells(self, start, occupied):
        first = self._to_cell(*start)
        if not self._free(first, occupied):
            return set()
        seen, queue = {first}, deque([first])
        while queue:
            r, c = queue.popleft()
            for nxt in ((r + 1, c), (r - 1, c), (r, c + 1), (r, c - 1)):
                if nxt not in seen and self._free(nxt, occupied):
                    seen.add(nxt)
                    queue.append(nxt)
        return seen


def _steer_toward(pose, x, y, speed=0.65):
    err = (
        math.degrees(math.atan2(y - pose.y, x - pose.x)) - pose.yaw_deg + 180
    ) % 360 - 180
    # World yaw increases counterclockwise; positive chassis x turns clockwise
    # (left = throttle + steer, right = throttle - steer).
    # Blend forward speed smoothly in wide arcs; only pivot in place on sharp turns.
    steer = 0.0 if abs(err) < 0.8 else round(max(-0.82, min(0.82, -err / 45)), 2)
    if abs(err) >= 72:
        throttle = 0.0
    else:
        arc = max(0.30, math.cos(math.radians(min(72.0, abs(err) * 1.05))))
        throttle = round(speed * arc, 2)
    return steer, throttle


class AreaPatrol:
    """Visit each navigable map sector in shuffled order, following camera fixes."""

    def __init__(
        self,
        grid: GridPlanner,
        settings: PatrolConfig,
        rng=None,
        *,
        cruise_only: bool = True,
    ):
        self.grid = grid
        self.settings = settings
        self.rng = rng or random.Random()
        self.cruise_only = cruise_only
        self.sectors = {}
        # Sample goals throughout the arena; A* still uses the full finer grid.
        for row in range(2, grid.rows, 4):
            for col in range(2, grid.cols, 4):
                if grid._free((row, col)):
                    sector = col * 3 // grid.cols, row * 2 // grid.rows
                    self.sectors.setdefault(sector, []).append(grid._to_world(row, col))
        self.remaining = []
        self.last_sector = None
        self.path = []
        self.progress_xy = None
        self.progress_at = 0.0

    def _choose_goal(self, start, occupied):
        if not self.sectors:
            return []
        if not self.remaining:
            self.remaining = list(self.sectors)
            self.rng.shuffle(self.remaining)
            if len(self.remaining) > 1 and self.remaining[-1] == self.last_sector:
                self.remaining[0], self.remaining[-1] = self.remaining[-1], self.remaining[0]
        sector = self.remaining.pop()
        candidates = [p for p in self.sectors[sector]
                      if math.dist(p, start) >= 0.12 and self.grid._free(self.grid._to_cell(*p), occupied)]
        if not candidates:
            return []
        path = self.grid.plan_path(start, self.rng.choice(candidates), occupied)
        if not path:
            reachable = self.grid.reachable_cells(start, occupied)
            candidates = [p for p in candidates if self.grid._to_cell(*p) in reachable]
            if candidates:
                path = self.grid.plan_path(start, self.rng.choice(candidates), occupied)
        if path:
            self.last_sector = sector
            path.insert(0, self.grid._to_world(*self.grid._to_cell(*start)))
        return path

    def steer(self, pose, x, y, speed=None):
        heading = pose.yaw_deg + self.settings.roof_yaw_offset_deg
        bearing = math.degrees(math.atan2(y - pose.y, x - pose.x))
        error = (bearing - heading + 180) % 360 - 180
        steer = self.settings.turn_sign * max(-0.48, min(0.48, error / 58))
        base = self.settings.throttle if speed is None else min(speed, self.settings.throttle)
        return round(steer, 2), base if abs(error) <= 18 else 0.0

    def motion(self, pose, occupied):
        start = pose.x, pose.y
        if not pose.visible or not self.grid._free(self.grid._to_cell(*start), occupied):
            self.path.clear()
            return 0.0, 0.0
        now = time.monotonic()
        if not self.path or math.dist(start, self.path[-1]) < 0.045:
            self.path = self._choose_goal(start, occupied)
            self.progress_xy, self.progress_at = start, now
        if not self.path:
            return 0.0, 0.0
        if math.dist(start, self.progress_xy) >= 0.025:
            self.progress_xy, self.progress_at = start, now
        elif now - self.progress_at > 5.0:
            self.path.clear()
            return 0.0, 0.0
        # Only advance along the contiguous part of the route we can actually see
        # a clear segment to. Check parked and moving cars again at every decision.
        target_index = None
        for index, point in enumerate(self.path):
            if (math.dist(start, point) > 0.14
                    or not self.grid.segment_clear(start, point, occupied)):
                break
            target_index = index
        if target_index is None or math.dist(start, self.path[target_index]) < 0.002:
            self.path = self.grid.plan_path(start, self.path[-1], occupied)
            if self.path:
                self.path.insert(0, self.grid._to_world(*self.grid._to_cell(*start)))
            return 0.0, 0.0
        target = self.path[target_index]
        # Keep the current target until reached, even if it is the final one.
        del self.path[:target_index]
        steer, throttle = self.steer(pose, *target)
        if throttle:
            heading = math.radians(pose.yaw_deg + self.settings.roof_yaw_offset_deg)
            stride = min(0.045, math.dist(start, target))
            ahead = start[0] + stride * math.cos(heading), start[1] + stride * math.sin(heading)
            if not self.grid.segment_clear(start, ahead, occupied):
                return steer, 0.0
        return steer, round(throttle * min(1.0, math.dist(start, target) / 0.045), 2)


class AIBotController:
    """Two competitive strategies; both consider only category-correct recycling."""

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._planner = GridPlanner(config)
        self.patrol_grid = GridPlanner(config, cell_m=0.02)
        self._detector = FieldDetector(config)
        self._zone_targets = {}
        for name, zone in config.arena.zones.items():
            x0, y0, x1, y1 = zone.rect
            # Sample valid targets inside each configured recycling region.
            self._zone_targets[name] = [
                (round(x0 + 0.02 + ix * 0.04, 6), round(y0 + 0.02 + iy * 0.04, 6))
                for ix in range(round((x1 - x0) / 0.04))
                for iy in range(round((y1 - y0) / 0.04))
                if self._detector.locate_zone(
                    round(x0 + 0.02 + ix * 0.04, 6), round(y0 + 0.02 + iy * 0.04, 6)
                )
                == name
            ]

    def _select_target(
        self,
        role: CarRole,
        pose: CarPoseSnapshot,
        trash_items: list[TrashItem],
        remaining_s=math.inf,
        occupied=(),
    ):
        candidates = []
        for item in trash_items:
            if self._detector.zone_score(
                item.trash_type, self._detector.locate_zone(item.x, item.y)
            ):
                continue
            for name, points in self._zone_targets.items():
                zone = self._config.arena.zones[name]
                if zone.trash_type != item.trash_type:
                    continue
                for goal in sorted(
                    points, key=lambda p: math.dist(p, (item.x, item.y))
                )[:4]:
                    if not self._planner.segment_clear(
                        (item.x, item.y), goal, occupied
                    ):
                        continue
                    dx, dy = goal[0] - item.x, goal[1] - item.y
                    length = max(0.001, math.hypot(dx, dy))
                    behind = (
                        item.x - 0.075 * dx / length,
                        item.y - 0.075 * dy / length,
                    )
                    eta = (
                        math.dist((pose.x, pose.y), behind) + length
                    ) / 0.18 + self._config.game.score_settle_s
                    if eta > remaining_s:
                        continue
                    success = (
                        {"A": 0.95, "B": 0.60, "C": 0.40}
                        if role == "ai_safe"
                        else {"A": 0.80, "B": 0.85, "C": 0.75}
                    )[zone.label]
                    value = zone.score * success / max(eta, 0.1)
                    candidates.append(
                        (value, item, name, goal, behind, length, success)
                    )
        # Bound per-decision A* work. Rank by estimated utility, then refine the
        # best three distinct prop/zone choices using actual obstacle-aware length.
        candidates.sort(key=lambda c: c[0], reverse=True)
        best, seen = None, set()
        for _, item, name, goal, behind, length, success in candidates:
            key = (id(item), name)
            if key in seen:
                continue
            seen.add(key)
            path = self._planner.plan_path((pose.x, pose.y), behind, occupied)
            if path:
                travel = sum(
                    math.dist(a, b) for a, b in zip([(pose.x, pose.y)] + path, path)
                )
                eta = (travel + length) / 0.18 + self._config.game.score_settle_s
                value = self._config.arena.zones[name].score * success / max(eta, 0.1)
                if eta <= remaining_s and (best is None or value > best[0]):
                    best = value, item, name, goal
            if len(seen) >= 3:
                break
        return (best[1], best[2], best[3]) if best else None

    def _recover(self, pose, occupied, steer=_steer_toward):
        # Escape the hazard toward a nearby collision-free location, without crossing solids.
        a, det = self._config.arena, self._detector
        candidates = []
        for i in range(32):
            theta = i * 2 * math.pi / 32
            for distance in (0.10, 0.18, 0.26, 0.34):
                goal = (
                    pose.x + distance * math.cos(theta),
                    pose.y + distance * math.sin(theta),
                )
                if not self._planner._free(self._planner._to_cell(*goal), occupied):
                    continue
                steps = max(2, math.ceil(distance / 0.01))
                line = [
                    (
                        pose.x + (goal[0] - pose.x) * t / steps,
                        pose.y + (goal[1] - pose.y) * t / steps,
                    )
                    for t in range(steps + 1)
                ]
                ratios = [
                    det.danger_overlap_ratio(x, y, yaw_deg=pose.yaw_deg)
                    for x, y in line
                ]
                if any(
                    det.point_in_solid(
                        x, y, self._config.penalty.car_size_m / math.sqrt(2)
                    )
                    or not 0 <= x <= a.width_m
                    or any(math.hypot(x - ox, y - oy) < 0.12 for ox, oy in occupied)
                    for x, y in line
                ):
                    continue
                if any(b > aa + 0.002 for aa, b in zip(ratios, ratios[1:])):
                    continue
                candidates.append((distance, goal))
        if not candidates:
            return 0.0, 0.0
        return steer(pose, *min(candidates)[1], speed=0.65)

    def compute_motion(
        self, role, pose, penalty_state, trash_items, remaining_s=math.inf, occupied=(), patrol=None
    ):
        if (
            not pose.visible
            or penalty_state in ("PENALTY", "ELIMINATED")
            or role not in ("ai_safe", "ai_risky")
        ):
            return 0.0, 0.0
        if penalty_state in ("RECOVERY", "IMMUNE") and self._detector.danger_overlap_ratio(
            pose.x, pose.y, yaw_deg=pose.yaw_deg
        ) > 0:
            return self._recover(pose, occupied, patrol.steer if patrol else _steer_toward)
        if patrol is not None and patrol.cruise_only:
            return patrol.motion(pose, occupied)
        steer_fn = (
            patrol.steer
            if (patrol is not None and (patrol.settings.roof_yaw_offset_deg != 0 or patrol.settings.turn_sign != -1))
            else _steer_toward
        )
        # Once the prop reaches its correct zone, back off so the 1.5 s detached
        # settlement can begin. Merely stopping against it would never score.
        touching_recycled_target = any(
            math.hypot(t.x - pose.x, t.y - pose.y) < 0.09
            and self._detector.zone_score(
                t.trash_type, self._detector.locate_zone(t.x, t.y)
            )
            for t in trash_items
        )
        if touching_recycled_target:
            yaw_off = patrol.settings.roof_yaw_offset_deg if patrol is not None else 0.0
            angle = math.radians(pose.yaw_deg + yaw_off)
            rear = pose.x - 0.10 * math.cos(angle), pose.y - 0.10 * math.sin(angle)
            if self._planner.segment_clear((pose.x, pose.y), rear, occupied):
                return 0.0, -0.45
            return 0.0, 0.0
        selected = self._select_target(role, pose, trash_items, remaining_s, occupied)
        if selected is None:
            start_cell = self._planner._to_cell(pose.x, pose.y)
            if not self._planner._free(start_cell, occupied) and all(
                math.hypot(pose.x - ox, pose.y - oy) > 2 * self._planner.margin
                for ox, oy in occupied
            ):
                # Recover smoothly when a vehicle grazes a static boundary/island margin.
                seen_cells = {start_cell}
                q = deque([start_cell])
                while q and len(seen_cells) < 500:
                    r, c = q.popleft()
                    for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                        nxt = (r + dr, c + dc)
                        if nxt in seen_cells:
                            continue
                        if not (0 <= nxt[0] < self._planner.rows and 0 <= nxt[1] < self._planner.cols):
                            continue
                        if self._planner._free(nxt, occupied):
                            return steer_fn(pose, *self._planner._to_world(*nxt), speed=0.45)
                        seen_cells.add(nxt)
                        q.append(nxt)
            if patrol is not None:
                return patrol.motion(pose, occupied)
            return 0.0, 0.0
        item, _, goal = selected
        dx, dy = goal[0] - item.x, goal[1] - item.y
        distance = max(0.001, math.hypot(dx, dy))
        ux, uy = dx / distance, dy / distance
        behind = item.x - 0.08 * ux, item.y - 0.08 * uy
        along = (item.x - pose.x) * ux + (item.y - pose.y) * uy
        lateral = abs((item.x - pose.x) * uy - (item.y - pose.y) * ux)
        if (
            0 < along < 0.13
            and lateral < 0.028
            and self._planner.segment_clear((pose.x, pose.y), goal, occupied)
        ):
            return steer_fn(pose, *goal, speed=0.58)
        path = self._planner.plan_path((pose.x, pose.y), behind, occupied)
        # Pure-pursuit lookahead along the A* path (~18 cm) for smooth sweeping curves,
        # while verifying obstacle clearance on the direct segment.
        for waypoint in reversed(path[:18]):
            if self._planner.segment_clear((pose.x, pose.y), waypoint, occupied):
                dist_wp = math.dist((pose.x, pose.y), behind)
                cruise_speed = 0.62 if dist_wp > 0.16 else max(0.38, round(0.62 * dist_wp / 0.16, 2))
                return steer_fn(pose, *waypoint, speed=cruise_speed)
        if patrol is not None:
            return patrol.motion(pose, occupied)
        return 0.0, 0.0
