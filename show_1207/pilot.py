"""Autopilot for one SparkBot car (runs on the S100). It plays like a human player through ocean-board's own app socket
(bind_car + move), so nothing in ocean-board or in the car firmware is changed.
  loop: pick the nearest piece of trash that is not yet in its own zone -> drive round the obstacles to a point behind it
        -> push it straight into its zone -> back out -> drive home (where the car stood at start) -> next piece.
  pilot.py A1            run (stops when /opt/arm-station/pilot_on is removed, or Ctrl-C; the car is released)
  pilot.py A1 calib      only measure "which way is forward / which way does +x turn" and save it (pilot_cal.json)
Pose, trash and map come from GET :8080/api/state and the board's config. World: x right, y down the picture? -> whatever the
referee uses; we only use its own numbers. Car must be online, chassis online and seen by the referee camera."""
import asyncio, heapq, json, math, os, sys, time, urllib.request
import websockets
sys.path.insert(0, "/opt/ocean-clean-swarm/current/board/src")
from ocean_board.config import load_config
CAR = sys.argv[1] if len(sys.argv) > 1 else "A1"; ON = "/opt/arm-station/pilot_on"; CALF = "/opt/arm-station/pilot_cal.json"
A = load_config("/opt/ocean-clean-swarm/current/board/config/arena.s100.yaml").arena; CELL = 0.02; R = float(os.environ.get("R", "0.05")); V = float(os.environ.get("V", "0.8")); TURN = float(os.environ.get("TURN", "0.45"))
ZC = {}
for z in A.zones.values():
    xs = [p[0] for p in z.polygon]; ys = [p[1] for p in z.polygon]; c = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, min(xs))
    if z.trash_type not in ZC or z.label.endswith("bot") or True: ZC.setdefault(z.trash_type, c)
RECTS = [i.rect for i in A.islands] + [A.arm_zone_rect]; W = A.whirlpool


def say(m): print(time.strftime("%H:%M:%S"), m, flush=True)
def state(): return json.loads(urllib.request.urlopen("http://127.0.0.1:8080/api/state", timeout=3).read())


def blocked(x, y, extra=()):
    if not (R < x < A.width_m - R and A.buoy_y_min + R < y < A.buoy_y_max - R): return True
    if ((x - W.cx) / (W.rx + R)) ** 2 + ((y - W.cy) / (max(W.ry, W.lower_ry) + R)) ** 2 <= 1: return True
    if any(x0 - R <= x <= x1 + R and y0 - R <= y <= y1 + R for x0, y0, x1, y1 in RECTS): return True
    return any((x - ex) ** 2 + (y - ey) ** 2 < er ** 2 for ex, ey, er in extra)


def plan(a, b, extra=()):
    """A* on a 2 cm grid; returns way-points (thinned) or None"""
    ca = (round(a[0] / CELL), round(a[1] / CELL)); cb = (round(b[0] / CELL), round(b[1] / CELL)); free = lambda c: c == ca or not blocked(c[0] * CELL, c[1] * CELL, extra)
    if not free(cb): return None
    q = [(0, ca)]; came = {ca: None}; cost = {ca: 0}
    while q:
        _, c = heapq.heappop(q)
        if c == cb: break
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            n = (c[0] + dx, c[1] + dy)
            if not free(n): continue
            g = cost[c] + math.hypot(dx, dy)
            if g < cost.get(n, 1e9): cost[n] = g; came[n] = c; heapq.heappush(q, (g + math.hypot(n[0] - cb[0], n[1] - cb[1]), n))
    if cb not in came: return None
    path = []; c = cb
    while c: path.append((c[0] * CELL, c[1] * CELL)); c = came[c]
    path.reverse(); return path[4::4] + [b]


class Pilot:
    def __init__(self, ws): self.ws = ws; self.skip = set(); self.cal = json.load(open(CALF)).get(CAR, {"off": 0.0, "sign": -1.0}) if os.path.exists(CALF) else {"off": 0.0, "sign": -1.0}; self.g = {}
    async def move(self, x, y): await self.ws.send(json.dumps({"type": "move", "x": round(x, 3), "y": round(y, 3)}))
    async def pose(self):
        while os.path.exists(ON) or getattr(self, "lost", 0) < 20:       # while running: wait for the car to be put back instead of giving up
            self.g = await asyncio.to_thread(state); p = self.g["cars"][CAR]["pose"]
            if getattr(self, "lost", 0) == 20: say("car %s not seen by the referee camera: waiting for it to be put back on the sea" % CAR)
            if p["visible"]: self.lost = 0; return p["x"], p["y"], p["yaw_deg"] + self.cal["off"]
            self.lost = getattr(self, "lost", 0) + 1
            await self.move(0, -0.7 if 3 <= self.lost <= 9 else 0); await asyncio.sleep(0.15)      # camera lost the roof tag (usually at the edge): back out a little
        raise RuntimeError("car %s not seen by the referee camera" % CAR)
    def alive(self): return os.path.exists(ON) and self.g.get("match_state") in ("idle", "running")
    async def calib(self):
        x0, y0, h0 = await self.pose(); t = time.time()
        await self.move(0, 0); await asyncio.sleep(0.2)
        while time.time() - t < 1.4: await self.move(0, 0.8); await asyncio.sleep(0.1)
        await self.move(0, 0); await asyncio.sleep(0.6); x1, y1, h1 = await self.pose(); d = math.hypot(x1 - x0, y1 - y0)
        if d < 0.02: raise RuntimeError("the car moved only %.0f mm on a forward command: locked, or the chassis is not answering" % (d * 1000))
        self.cal["off"] = ((math.degrees(math.atan2(y1 - y0, x1 - x0)) - (h0 - self.cal["off"]) + 180) % 360) - 180; t = time.time()
        while time.time() - t < 0.6: await self.move(0.7, 0); await asyncio.sleep(0.1)
        await self.move(0, 0); await asyncio.sleep(0.6); x2, y2, h2 = await self.pose(); dy = ((h2 - h1 + 180) % 360) - 180
        self.cal["sign"] = -1.0 if dy < 0 else 1.0                       # +x made the heading go down -> same as the board's own rule (-err)
        allc = json.load(open(CALF)) if os.path.exists(CALF) else {}; allc[CAR] = self.cal; json.dump(allc, open(CALF, "w")); say("calibrated %s: forward moved %.0f mm, heading offset %.0f deg, +x turned %.0f deg -> sign %+.0f" % (CAR, d * 1000, self.cal["off"], dy, self.cal["sign"]))
    async def goto(self, tx, ty, tol=0.04, v=V, tmo=25, back=False):
        t0 = time.time()
        while time.time() - t0 < tmo and self.alive():
            x, y, h = await self.pose(); d = math.hypot(tx - x, ty - y)
            if d < tol: break
            err = ((math.degrees(math.atan2(ty - y, tx - x)) - h + 180) % 360) - 180
            await self.move(max(-TURN, min(TURN, self.cal["sign"] * err / 110)), (v if d > 0.12 else v * 0.8) if abs(err) < 30 else 0.0); await asyncio.sleep(0.1)
        await self.move(0, 0); return time.time() - t0 < tmo
    async def follow(self, target, extra=()):
        x, y, _ = await self.pose(); path = plan((x, y), target, extra)
        if path is None: say("no free way to (%.2f, %.2f)" % target); return False
        for i, p in enumerate(path):
            if not await self.goto(p[0], p[1], tol=0.05 if i < len(path) - 1 else 0.035): return False
        return True
    async def run(self):
        home = (await self.pose())[:2]; home = (max(home[0], 0.16), min(max(home[1], 0.2), 0.78)); say("home (%.2f, %.2f) | calibration %s" % (home[0], home[1], self.cal))
        while os.path.exists(ON):
            x, y, _ = await self.pose()
            if not self.alive(): await asyncio.sleep(1); continue
            todo = [t for t in self.g.get("trash_items", []) if not t.get("potential_points") and t["type"] in ZC and not blocked(t["x"], t["y"]) and 0.28 < t["x"] < ZC[t["type"]][2] and t["uid"] not in self.skip]
            if not todo: say("nothing to push: waiting"); self.skip.clear(); await asyncio.sleep(4); continue
            t = min(todo, key=lambda t: math.hypot(t["x"] - x, t["y"] - y) + {"foam": 0, "bottle_cap": 0.1, "fishing_net": 0.5}[t["type"]]); zx, zy, zx0 = ZC[t["type"]]; ux, uy = zx - t["x"], zy - t["y"]; n = math.hypot(ux, uy); ux, uy = ux / n, uy / n
            behind = (t["x"] - ux * 0.16, t["y"] - uy * 0.16); others = [(o["x"], o["y"], 0.09) for o in self.g["trash_items"]] ; say("target %s %s at (%.2f, %.2f) -> zone (%.2f, %.2f)" % (t["uid"], t["type"], t["x"], t["y"], zx, zy))
            if blocked(*behind) or behind[0] < 0.14: say("cannot get behind it: skipped"); self.skip.add(t["uid"]); continue
            if not await self.follow(behind, [o for o in others if math.hypot(o[0] - t["x"], o[1] - t["y"]) > 0.02] + [(t["x"], t["y"], 0.07)]): self.skip.add(t["uid"]); await asyncio.sleep(1); continue
            await self.goto(zx0 + 0.05, zy + (t["y"] - zy) * 0.2, tol=0.04, v=V * 0.9, tmo=14); say("pushed")
            t0 = time.time()
            while time.time() - t0 < 1.2: await self.move(0, -0.5); await asyncio.sleep(0.1)
            await self.move(0, 0); await self.follow(home, others); say("home")
        await self.move(0, 0)


async def main():
    async with websockets.connect("ws://127.0.0.1:8765/ws/app") as ws:
        await ws.send(json.dumps({"type": "bind_car", "car_id": CAR, "client_name": "autopilot"}))
        for _ in range(30):
            m = json.loads(await asyncio.wait_for(ws.recv(), 5))
            if m.get("type") == "bind_ack": break
        say("bind: %s" % json.dumps(m, ensure_ascii=False)[:160])
        if not m.get("ok"): return "busy"
        async def drain():
            async for _ in ws: pass
        d = asyncio.create_task(drain()); p = Pilot(ws)
        try:
            if "calib" in sys.argv or not os.path.exists(CALF) or CAR not in json.load(open(CALF)): await p.calib()
            if "calib" not in sys.argv: open(ON, "a").close(); await p.run()
        except Exception as e: say("stopped: %s" % e)
        finally:
            try: await p.move(0, 0); await ws.send(json.dumps({"type": "unbind_car"}))
            except Exception: pass
            d.cancel()

open(ON, "a").close() if "calib" not in sys.argv else None
while True:                                                             # a human may hold the car: try again every 4 s, take it when it is free
    try: r = asyncio.run(main())
    except Exception as e: r = "busy"; say("link lost: %s" % e)
    if r != "busy" or "calib" in sys.argv or not os.path.exists(ON): break
    time.sleep(4)
