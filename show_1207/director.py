"""Demo director for "蓝色大循环" (runs on the S100): the always-running loop of the two arms.
Reads ocean-board's public state (GET :8080/api/state) and the gantry picture; drives the arms only through OUR action
services (:8092 PiPER-X, X5:8097 A03). ocean-board itself is not touched.

Physical switch: while the chequered calibration sheet (5x5 tag board) lies in the gantry picture the demo is on hold
(arms still, no new match); 5 s after it is taken away the demo runs. Putting it back stops new actions.
The loop runs while the switch file /opt/arm-station/show_on exists (the 机械臂循环 button on the conductor page :8093
creates / removes it). Switch off = everything is only printed ("DRY").
  1. recycle arm (main job): clear the colour mats until nothing is left. A thing that has just arrived (pushed in by a car) is
     taken first; otherwise the types are taken in turn, foam first, then cap, then net. Mats empty or tray full -> wait.
  2. soft arm, first priority: when a thing lies on its landing point in the tray it takes it and drops it back to the sea.
     The two arms are never over the tray together.
  4. soft arm patrol: a big gesture every IDLE s (wave, look, dance, peek, nod)
  3. events from the game: a driver boards -> A03 wave | a car is penalised -> shake | a score -> cheer | match finished -> bow
     | a car enters the challenge zone (challenge_zone.json, make it with `director.py mark A1`) -> peek
One action per arm at a time; an event that arrives while the A03 is busy is dropped."""
import json, os, sys, time, urllib.request
import cv2, numpy as np
sys.path.insert(0, "/opt/arm-station"); import zone_objs
X5 = os.environ.get("X5", "192.168.1.192"); A03 = "http://%s:8097" % X5; ARM = "http://127.0.0.1:8092"; BOARD = "http://127.0.0.1:8080/api/state"
SW = "/opt/arm-station/show_on"; ZF = "/opt/arm-station/challenge_zone.json"; IDLE = float(os.environ.get("IDLE", "20"))


def http(url, body=None, t=5):
    r = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try: return json.loads(urllib.request.urlopen(r, timeout=t).read())
    except urllib.error.HTTPError as e: return json.loads(e.read() or b"{}")
    except Exception as e: return {"ok": False, "error": str(e)}


HOLD = "/tmp/demo_hold"; DET = cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_5X5_50)); B = {"on": True, "t": 0.0, "free": 0.0}


def board():
    """the physical switch: the chequered calibration sheet lying in the gantry picture = demo on hold. Start 5 s after it is taken away."""
    if time.time() - B["t"] > 1.5:
        B["t"] = time.time()
        try:
            im = cv2.imdecode(np.frombuffer(urllib.request.urlopen("http://127.0.0.1:8090/snapshot/top.jpg", timeout=5).read(), np.uint8), 1)
            ids = DET.detectMarkers(im)[1]; n = 0 if ids is None else len(ids)
        except Exception: n = 99                                         # no picture = hold
        if n >= 6: B["on"] = True; B["free"] = 0.0; open(HOLD, "w").close()
        elif n == 0:
            B["free"] = B["free"] or time.time()
            if time.time() - B["free"] > 5 and B["on"]: B["on"] = False
            if not B["on"] and os.path.exists(HOLD): os.remove(HOLD)
    return B["on"]


def live(): return os.path.exists(SW) and not B["on"]
def say(m): print(time.strftime("%H:%M:%S"), ("" if live() else "DRY  ") + m, flush=True)
LAST = [time.time(), 0]


def gesture(name, why):
    LAST[0] = time.time()
    if not live(): return say("%s -> A03 %s" % (why, name))
    r = http(A03 + "/gesture", {"name": name}); say("%s -> A03 %s: %s" % (why, name, r.get("started") or r.get("error")))


LAND = (517, 233); SPOT = [None, "", False, False]                                    # the soft arm's best landing point in the tray (1280 px); where to put the next object


def tray_spot(im):
    """Where the recycle arm should set the next object down (tray fraction), from the picture:
    the soft arm's landing point if nothing lies within 4 cm of it; otherwise the emptiest place of the tray that is
    at least 9 cm away from the landing point, so a thing the soft arm did not take is never buried."""
    t = http(ARM + "/state").get("tray_px") or [635, 157, 407, 539]; x0, y0, w, h = [int(v / 1.5) for v in t]; m = 28
    g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY); occ = (g > 135).astype(np.uint8); occ[:y0 + m] = 0; occ[y0 + h - m:] = 0; occ[:, :x0 + m] = 0; occ[:, x0 + w - m:] = 0
    occ = cv2.morphologyEx(occ, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)); dist = cv2.distanceTransform(1 - occ, cv2.DIST_L2, 5)
    SPOT[2:] = [bool(dist[LAND[1], LAND[0]] <= 45), int(occ.sum()) > 300]   # landing point occupied; anything in the tray
    if dist[LAND[1], LAND[0]] > 45: u, v, why = LAND[0], LAND[1], "the soft arm's landing point (free)"
    else:
        best = None
        for yy in range(y0 + m + 30, y0 + h - m - 29, 20):
            for xx in range(x0 + m + 30, x0 + w - m - 29, 20):
                if (xx - LAND[0]) ** 2 + (yy - LAND[1]) ** 2 < 90 ** 2: continue
                d = min(dist[yy, xx], xx - x0 - m, x0 + w - m - xx, yy - y0 - m, y0 + h - m - yy + 40)
                if best is None or d > best[0]: best = (d, xx, yy)
        if best is None: best = (0, x0 + w // 2, y0 + h // 2)
        u, v, why = best[1], best[2], ("a free place away from the landing point" if best[0] >= 40 else "the emptiest place of a crowded tray")
    return [round((u - x0) / w, 3), round((v - y0) / h, 3)], why


def mats():
    try:
        im = cv2.imdecode(np.frombuffer(urllib.request.urlopen("http://127.0.0.1:8090/snapshot/top.jpg", timeout=5).read(), np.uint8), 1)
        im = cv2.resize(im, (1280, 720)); SPOT[0], SPOT[1] = tray_spot(im)
        return [(k, p) for k, v in zone_objs.find(im).items() for p in v]
    except Exception as e: say("mat picture failed: %s" % e); return []


if len(sys.argv) > 2 and sys.argv[1] == "mark":
    c = http(BOARD)["cars"][sys.argv[2]]["pose"]
    if not c.get("visible"): sys.exit("car %s is not seen by the referee camera" % sys.argv[2])
    json.dump({"x": c["x"], "y": c["y"], "r": 0.18}, open(ZF, "w")); sys.exit("challenge zone saved: %s" % open(ZF).read())

ORDER = ["foam", "cap", "net"]; R = {"turn": 0, "known": [], "a03_try": 0.0, "occ": False}


def near(p, q, d=25): return abs(p[0] - q[0]) + abs(p[1] - q[1]) < d
def a03_state(): return http(A03 + "/state")
def a03_picking(): return str(a03_state().get("running") or "").startswith(("pick", "clear"))


prev = None; inside = {}; seen = []; t_mat = 0; was = None; say("director up")
while True:
    hold_before = B["on"]; board()
    if B["on"] and not hold_before and os.path.exists(SW):               # the sheet was just put back: end now, no last gesture
        http(A03 + "/stop", {}); time.sleep(0.3); http(A03 + "/home", {}); print(time.strftime("%H:%M:%S"), "sheet back: soft arm stopped and sent home; the recycle arm only finishes the object it already holds", flush=True)
    if live() != was: was = live(); print(time.strftime("%H:%M:%S"), "ARM LOOP " + ("ON: the arms move" if was else "OFF: printing only (%s)" % ("calibration sheet on the table" if B["on"] else "panel switch off")), flush=True); LAST[0] = time.time()
    # 1. recycle arm: clear the mats. A thing that has just arrived goes first; otherwise take the types in turn, foam first.
    if time.time() - t_mat > 3:
        t_mat = time.time(); now = mats(); stable = [(k, p) for k, p in now if any(k == k2 and near(p, q) for k2, q in seen)]; seen = now
        R["occ"] = SPOT[3]                                              # something lies in the tray: the soft arm may try                     # something lies on the soft arm's landing point
        want = R["occ"] and time.time() - R["a03_try"] > 60              # the soft arm is due to take the thing on its landing point: it goes first
        if stable and not want and not http(ARM + "/state").get("busy") and not a03_picking():
            fresh = [o for o in stable if R["known"] and not any(o[0] == k and near(o[1], q, 40) for k, q in R["known"])]
            if fresh: k, p = fresh[0]; why = "just arrived"
            else:
                k = next((ORDER[(R["turn"] + i) % 3] for i in range(3) if any(o[0] == ORDER[(R["turn"] + i) % 3] for o in stable)), stable[0][0]); p = next(o[1] for o in stable if o[0] == k); why = "turn of " + k
            if SPOT[0] is None:
                if int(time.time()) % 30 < 3: say("tray full: the recycle arm waits")
            elif live():
                r = http(ARM + "/pick", {"cls": k, "px": p, "drop": SPOT[0], "drop_z": 0.03}); say("mats hold %d -> PiPER-X takes %s at %s (%s), sets it down on %s: %s" % (len(now), k, p, why, SPOT[1], r.get("started") or r.get("error")))
                if r.get("started") and not fresh: R["turn"] = (ORDER.index(k) + 1) % 3
            elif int(time.time()) % 30 < 3: say("mats hold %d -> PiPER-X would take %s at %s (%s)" % (len(now), k, p, why))
        R["known"] = stable if stable or not now else R["known"]
        try:                                                             # plain-language status for the control page
            pb = http(ARM + "/state"); ab = a03_state(); CN = {"foam": "泡沫", "cap": "瓶盖", "net": "渔网"}; run = str(pb.get("running") or "")
            ps = ("正在夹" + CN.get(run.split()[-1], "") + "，放进盆里（一件约 30 秒）") if pb.get("busy") else "让软臂先去盆里夹，等它夹完" if (want or a03_picking()) else "垫子已清空，等新垃圾进来" if not now else "看到 %d 件，等它们停稳 3 秒再夹" % len(now) if not stable else "准备夹下一件"
            ar = str(ab.get("running") or ""); as_ = "正在从盆里夹取，投回海面" if ar.startswith(("pick", "clear")) else ("正在做动作：" + ar.replace("gesture ", "")) if ar else "待命，%d 秒后做下一个动作" % max(0, IDLE - (time.time() - LAST[0]))
            json.dump({"t": time.time(), "mode": "循环中 · 真动" if live() else ("暂停：标定纸在桌上" if B["on"] else "暂停：面板开关关着"), "piper": ps if live() else "停", "a03": as_ if live() else "停",
                       "mats": {CN[k]: sum(1 for o in now if o[0] == k) for k in CN}, "next": CN[ORDER[R["turn"]]]}, open("/tmp/arm_now.json.tmp", "w"), ensure_ascii=False); os.replace("/tmp/arm_now.json.tmp", "/tmp/arm_now.json")
        except Exception as e: print("status failed", e, flush=True)
        # 2. soft arm, first priority: a thing lies on its landing point -> take it out of the tray (never while the recycle arm is over the tray)
        if want:
            LAST[0] = time.time()                                        # hold the patrol gestures back so the soft arm gets free for the pick
        if want and not http(ARM + "/state").get("busy") and not a03_state().get("busy"):
            R["a03_try"] = time.time(); LAST[0] = time.time()
            if live(): r = http(A03 + "/pick", {"max_px": 60}); say("tray holds something -> A03 tries to take it: %s" % (r.get("started") or r.get("error")))
            else: say("tray holds something -> A03 would try")
    # 3. game events
    g = http(BOARD)
    if "cars" in g:
        cur = {"state": g.get("match_state"), "cars": {c: (bool(v.get("claimed_by")), v.get("penalty_state"), v.get("score", 0)) for c, v in g["cars"].items()}}
        if prev:
            for c, v in cur["cars"].items():
                p = prev["cars"].get(c, v)
                if v[0] and not p[0]: gesture("wave", "%s boarded" % c)
                if v[1] == "PENALTY" and p[1] != "PENALTY": gesture("shake", "%s penalised" % c)
                if v[2] > p[2]: gesture("cheer", "%s scored +%s" % (c, v[2] - p[2]))
            z = json.load(open(ZF)) if os.path.exists(ZF) else None
            for c, v in g["cars"].items():
                po = v.get("pose") or {}
                if not (z and po.get("visible")): continue
                now_in = ((po["x"] - z["x"]) ** 2 + (po["y"] - z["y"]) ** 2) ** 0.5 < z["r"] * (1.25 if inside.get(c) else 1.0)
                if now_in and not inside.get(c): gesture("peek", "%s entered the challenge zone" % c)
                inside[c] = now_in
            if cur["state"] != prev["state"]:
                say("match: %s -> %s" % (prev["state"], cur["state"]))
                if cur["state"] == "finished": gesture("bow", "match finished")
        prev = cur
    # 4. patrol: a fun gesture every IDLE seconds
    if time.time() - LAST[0] > IDLE:
        LAST[1] += 1; gesture(("wave", "look", "dance", "peek", "nod")[LAST[1] % 5], "patrol")
    time.sleep(0.5)
