from __future__ import annotations

import heapq
import math
from dataclasses import dataclass

import cv2

from ocean_board.config import AppConfig, CarRole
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
        for r in range(self.rows):
            for c in range(self.cols):
                x, y = self._to_world(r, c)
                self.blocked[r][c] = (
                    x < self.margin
                    or x > a.width_m - self.margin
                    or y < a.buoy_y_min + self.margin
                    or y > a.buoy_y_max - self.margin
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
        steps = max(1, math.ceil(math.dist(start, goal) / (self.cell_m / 2)))
        return all(
            self._free(
                self._to_cell(
                    start[0] + (goal[0] - start[0]) * i / steps,
                    start[1] + (goal[1] - start[1]) * i / steps,
                ),
                occupied,
            )
            for i in range(steps + 1)
        )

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


def _steer_toward(pose, x, y, speed=0.65):
    err = (
        math.degrees(math.atan2(y - pose.y, x - pose.x)) - pose.yaw_deg + 180
    ) % 360 - 180
    # World yaw increases counterclockwise; positive chassis x turns clockwise
    # (left = throttle + steer, right = throttle - steer).
    # Rotate in place before driving across a planned corridor.
    return round(max(-0.85, min(0.85, -err / 55)), 2), speed if abs(err) < 35 else 0.0


class AIBotController:
    """Two competitive strategies; both consider only category-correct recycling."""

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._planner = GridPlanner(config)
        self._detector = FieldDetector(config)
        self._zone_targets = {}
        for name, zone in config.arena.zones.items():
            x0, y0, x1, y1 = zone.rect
            # Sampling cell centres also finds targets in the 4 cm nested rings.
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

    def _recover(self, pose, occupied):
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
        return _steer_toward(pose, *min(candidates)[1], speed=0.65)

    def compute_motion(
        self, role, pose, penalty_state, trash_items, remaining_s=math.inf, occupied=()
    ):
        if (
            not pose.visible
            or penalty_state == "PENALTY"
            or role not in ("ai_safe", "ai_risky")
        ):
            return 0.0, 0.0
        if penalty_state == "RECOVERY":
            return self._recover(pose, occupied)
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
            angle = math.radians(pose.yaw_deg)
            rear = pose.x - 0.10 * math.cos(angle), pose.y - 0.10 * math.sin(angle)
            if self._planner.segment_clear((pose.x, pose.y), rear, occupied):
                return 0.0, -0.45
            return 0.0, 0.0
        selected = self._select_target(role, pose, trash_items, remaining_s, occupied)
        if selected is None:
            return 0.0, 0.0
        item, _, goal = selected
        dx, dy = goal[0] - item.x, goal[1] - item.y
        distance = max(0.001, math.hypot(dx, dy))
        ux, uy = dx / distance, dy / distance
        behind = item.x - 0.075 * ux, item.y - 0.075 * uy
        along = (item.x - pose.x) * ux + (item.y - pose.y) * uy
        lateral = abs((item.x - pose.x) * uy - (item.y - pose.y) * ux)
        if (
            0 < along < 0.12
            and lateral < 0.025
            and self._planner.segment_clear((pose.x, pose.y), goal, occupied)
        ):
            return _steer_toward(pose, *goal, speed=0.65)
        path = self._planner.plan_path((pose.x, pose.y), behind, occupied)
        # A* validates adjacent edges, not shortcuts across a corner. Only skip
        # waypoints when the direct segment preserves the same obstacle margin.
        for waypoint in reversed(path[:4]):
            if self._planner.segment_clear((pose.x, pose.y), waypoint, occupied):
                return _steer_toward(pose, *waypoint, speed=0.65)
        return 0.0, 0.0
