from __future__ import annotations

import heapq
import math
from dataclasses import dataclass

from ocean_board.config import AppConfig, CarRole
from ocean_board.protocol import CarPoseSnapshot
from ocean_board.vision.field_detector import TrashItem


@dataclass
class GridPlanner:
    """2D occupancy grid A* planner avoiding the 4 islands, whirlpool, and buoy borders."""

    config: AppConfig
    cell_m: float = 0.05

    def __post_init__(self) -> None:
        arena = self.config.arena
        self.cols = max(4, int(round(arena.width_m / self.cell_m)))
        self.rows = max(4, int(round(arena.height_m / self.cell_m)))
        self.blocked: list[list[bool]] = [[False] * self.cols for _ in range(self.rows)]

        margin = 0.055
        wp = arena.whirlpool
        for r in range(self.rows):
            wy = (r + 0.5) * self.cell_m
            for c in range(self.cols):
                wx = (c + 0.5) * self.cell_m
                if wy < (arena.buoy_y_min + 0.04) or wy > (arena.buoy_y_max - 0.04):
                    self.blocked[r][c] = True
                    continue
                for isl in arena.islands:
                    x0, y0, x1, y1 = isl.rect
                    if (x0 - margin) <= wx <= (x1 + margin) and (y0 - margin) <= wy <= (y1 + margin):
                        self.blocked[r][c] = True
                        break
                if not self.blocked[r][c]:
                    nx = (wx - wp.cx) / max(1e-4, wp.rx + margin)
                    ny = (wy - wp.cy) / max(1e-4, wp.ry + margin)
                    if (nx * nx + ny * ny) <= 1.0:
                        self.blocked[r][c] = True

    def _to_cell(self, x: float, y: float) -> tuple[int, int]:
        c = max(0, min(self.cols - 1, int(x / self.cell_m)))
        r = max(0, min(self.rows - 1, int(y / self.cell_m)))
        return r, c

    def _to_world(self, r: int, c: int) -> tuple[float, float]:
        return (c + 0.5) * self.cell_m, (r + 0.5) * self.cell_m

    def _nearest_free(self, cell: tuple[int, int]) -> tuple[int, int]:
        sr, sc = cell
        if not self.blocked[sr][sc]:
            return cell
        best = cell
        best_d = 1e9
        for r in range(self.rows):
            for c in range(self.cols):
                if not self.blocked[r][c]:
                    d = (r - sr) ** 2 + (c - sc) ** 2
                    if d < best_d:
                        best_d = d
                        best = (r, c)
        return best

    def plan_path(self, start: tuple[float, float], goal: tuple[float, float]) -> list[tuple[float, float]]:
        s = self._nearest_free(self._to_cell(*start))
        g = self._nearest_free(self._to_cell(*goal))
        if s == g:
            return [goal]

        open_heap: list[tuple[float, tuple[int, int]]] = [(0.0, s)]
        came_from: dict[tuple[int, int], tuple[int, int]] = {}
        g_score: dict[tuple[int, int], float] = {s: 0.0}

        dirs = (
            (-1, 0, 1.0), (1, 0, 1.0), (0, -1, 1.0), (0, 1, 1.0),
            (-1, -1, 1.414), (-1, 1, 1.414), (1, -1, 1.414), (1, 1, 1.414),
        )

        while open_heap:
            _, curr = heapq.heappop(open_heap)
            if curr == g:
                path: list[tuple[float, float]] = []
                node = curr
                while node in came_from:
                    path.append(self._to_world(*node))
                    node = came_from[node]
                path.reverse()
                return path or [goal]

            cr, cc = curr
            for dr, dc, step_cost in dirs:
                nr, nc = cr + dr, cc + dc
                if not (0 <= nr < self.rows and 0 <= nc < self.cols):
                    continue
                if self.blocked[nr][nc]:
                    continue
                tentative = g_score[curr] + step_cost
                nxt = (nr, nc)
                if tentative < g_score.get(nxt, 1e9):
                    came_from[nxt] = curr
                    g_score[nxt] = tentative
                    h = math.hypot(g[0] - nr, g[1] - nc)
                    heapq.heappush(open_heap, (tentative + h, nxt))

        return [goal]


def _steer_toward(pose: CarPoseSnapshot, target_x: float, target_y: float, speed: float = 0.65) -> tuple[float, float]:
    dx = target_x - pose.x
    dy = target_y - pose.y
    desired_yaw = math.degrees(math.atan2(dy, dx))
    err_deg = (desired_yaw - pose.yaw_deg + 180.0) % 360.0 - 180.0
    steer = max(-0.85, min(0.85, err_deg / 55.0))
    forward = speed if abs(err_deg) < 40.0 else 0.12
    return round(steer, 2), round(forward, 2)


class AIBotController:
    """Controls ai_safe, ai_risky, and A5 ai_current (Ocean Current Disruptor)."""

    PATROL_WAYPOINTS: tuple[tuple[float, float], ...] = (
        (0.55, 0.25),
        (1.08, 0.22),
        (1.12, 0.66),
        (0.66, 0.60),
    )

    def __init__(self, config: AppConfig) -> None:
        self._config = config
        self._planner = GridPlanner(config)
        self._zone_centers: dict[str, tuple[float, float, int]] = {}
        for name, z in config.arena.zones.items():
            xs = [p[0] for p in z.polygon]
            ys = [p[1] for p in z.polygon]
            self._zone_centers[name] = (sum(xs) / len(xs), sum(ys) / len(ys), z.multiplier)
        self._patrol_idx: int = 0

    def _select_target(
        self,
        role: CarRole,
        pose: CarPoseSnapshot,
        trash_items: list[TrashItem],
    ) -> tuple[TrashItem, str, tuple[float, float]] | None:
        unsorted = [t for t in trash_items if t.zone is None]
        if not unsorted:
            return None

        best: tuple[float, TrashItem, str, tuple[float, float]] | None = None
        for item in unsorted:
            base_pts = self._config.trash_types.get(item.trash_type).base_points if item.trash_type in self._config.trash_types else 1
            for zname, (zx, zy, mult) in self._zone_centers.items():
                d_car = math.hypot(item.x - pose.x, item.y - pose.y)
                d_push = math.hypot(zx - item.x, zy - item.y)
                est_time = max(0.6, (d_car + d_push) / 0.28)

                if role == "ai_safe":
                    # Steady AI: prefers upper lane A_top & close plastic items
                    lane_bonus = 1.4 if zname == "A_top" else (0.9 if mult == 1 else 0.35)
                    p_success = 0.90 if mult == 1 else 0.45
                    score = (base_pts * mult * p_success * lane_bonus) / est_time
                else:
                    # Risky AI: hunts net/bonus & B/C high-multiplier nested zones
                    risk_bonus = 1.6 if mult >= 2 else 0.7
                    value_bonus = 1.35 if item.trash_type in ("net", "bonus") else 0.9
                    p_success = 0.78 if mult == 2 else (0.65 if mult == 3 else 0.92)
                    score = (base_pts * mult * p_success * risk_bonus * value_bonus) / est_time

                if best is None or score > best[0]:
                    best = (score, item, zname, (zx, zy))

        if best is None:
            return None
        return best[1], best[2], best[3]

    def compute_motion(
        self,
        role: CarRole,
        pose: CarPoseSnapshot,
        penalty_state: str,
        trash_items: list[TrashItem],
    ) -> tuple[float, float]:
        if not pose.visible or penalty_state == "PENALTY":
            return 0.0, 0.0

        # If in RECOVERY, steer directly to safe mid-field via A*
        if penalty_state == "RECOVERY":
            path = self._planner.plan_path((pose.x, pose.y), (0.72, 0.45))
            wx, wy = path[0]
            return _steer_toward(pose, wx, wy, speed=0.50)

        # 5th Car: Ocean Current Disruptor pushing high-reward bonus block across lanes
        if role == "ai_current":
            bonus_items = [t for t in trash_items if t.trash_type == "bonus" and t.zone is None]
            wp_x, wp_y = self.PATROL_WAYPOINTS[self._patrol_idx]
            if math.hypot(wp_x - pose.x, wp_y - pose.y) < 0.14:
                self._patrol_idx = (self._patrol_idx + 1) % len(self.PATROL_WAYPOINTS)
                wp_x, wp_y = self.PATROL_WAYPOINTS[self._patrol_idx]

            if bonus_items:
                b = min(bonus_items, key=lambda t: math.hypot(t.x - pose.x, t.y - pose.y))
                ux, uy = wp_x - b.x, wp_y - b.y
                norm = max(1e-4, math.hypot(ux, uy))
                behind_x = b.x - 0.09 * (ux / norm)
                behind_y = b.y - 0.09 * (uy / norm)
                goal = (wp_x, wp_y) if math.hypot(pose.x - behind_x, pose.y - behind_y) < 0.08 else (behind_x, behind_y)
            else:
                goal = (wp_x, wp_y)

            path = self._planner.plan_path((pose.x, pose.y), goal)
            return _steer_toward(pose, path[0][0], path[0][1], speed=0.60)

        # Competitive AI (ai_safe / ai_risky)
        selection = self._select_target(role, pose, trash_items)
        if selection is None:
            return 0.0, 0.0

        item, _, (zx, zy) = selection
        ux, uy = zx - item.x, zy - item.y
        norm = max(1e-4, math.hypot(ux, uy))
        ux /= norm
        uy /= norm

        behind_x = max(0.08, min(self._config.arena.width_m - 0.08, item.x - 0.10 * ux))
        behind_y = max(0.08, min(self._config.arena.height_m - 0.08, item.y - 0.10 * uy))

        dist_to_behind = math.hypot(behind_x - pose.x, behind_y - pose.y)
        dist_to_item = math.hypot(item.x - pose.x, item.y - pose.y)

        if dist_to_behind < 0.09 or (dist_to_item < 0.13 and ((item.x - pose.x) * ux + (item.y - pose.y) * uy) > 0):
            # Aligned behind trash -> push toward scoring zone
            return _steer_toward(pose, zx, zy, speed=0.68)

        path = self._planner.plan_path((pose.x, pose.y), (behind_x, behind_y))
        return _steer_toward(pose, path[0][0], path[0][1], speed=0.62)
