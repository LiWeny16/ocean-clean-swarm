"""Match conductor for ocean-board (runs on the S100, port 8093). The "main loop" of the demo:
  idle/finished + a driver has boarded a car  -> countdown -> match_start
  finished for HOLD seconds                   -> match_reset -> wait for the next driver
plus a status page with big manual buttons (start / pause / resume / finish / reset) and an AUTO switch.
It only uses ocean-board's own app socket (ws://127.0.0.1:8765/ws/app: admin_login + match_* commands) and
GET :8080/api/state. Nothing in ocean-board is changed. The admin PIN is read from the file PIN_FILE (chmod 600),
typed there by a team member; it is never shown on the page.
Run: /opt/ocean-clean-swarm/current/board/.venv/bin/python /opt/arm-station/conductor.py"""
import asyncio, json, os, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import websockets
PIN_FILE = "/opt/arm-station/admin_pin"; HUB = "ws://127.0.0.1:8765/ws/app"; STATE = "http://127.0.0.1:8080/api/state"
COUNTDOWN, HOLD = 5, 12; SHOW = "/opt/arm-station/show_on"
MEM = {}                                                                # PIN typed on the page: kept in memory only, never written or shown
S = {"auto": False, "note": "starting", "admin": False, "game": {}, "countdown": None, "log": []}; Q = None; LOOP = None


def say(m):
    if m == S["note"]: return
    S["note"] = m; S["log"] = (S["log"] + [time.strftime("%H:%M:%S ") + m])[-12:]; print(m, flush=True)


def game():
    try: return json.loads(urllib.request.urlopen(STATE, timeout=3).read())
    except Exception as e: return {"error": str(e)}


def boarded(g): return [c for c, v in (g.get("cars") or {}).items() if v.get("claimed_by")]


async def main():
    global Q; Q = asyncio.Queue(); fin_t = None; cd_t = None
    while True:
        try:
            pin = MEM.get("pin") or (open(PIN_FILE).read().strip() if os.path.exists(PIN_FILE) else "")
            if not pin: S["admin"] = False; S["game"] = await asyncio.to_thread(game); say("no admin PIN yet: type it on this page"); await asyncio.sleep(1.5); continue
            async with websockets.connect(HUB) as ws:
                await ws.send(json.dumps({"type": "admin_login", "pin": pin})); ok = False
                for _ in range(20):
                    m = json.loads(await asyncio.wait_for(ws.recv(), 5))
                    if m.get("type") == "admin_ack": ok = bool(m.get("ok")); break
                S["admin"] = ok
                if not ok: MEM.pop("pin", None); say("admin PIN refused by ocean-board: type it again"); await asyncio.sleep(3); continue
                say("connected as admin")
                async def drain():
                    async for raw in ws:
                        m = json.loads(raw)
                        if m.get("type") in ("match_ack", "error"): say("board: %s" % json.dumps(m, ensure_ascii=False)[:140])
                dr = asyncio.create_task(drain())
                try:
                    while not dr.done():
                        g = await asyncio.to_thread(game); S["game"] = g; st = g.get("match_state"); now = time.time()
                        while not Q.empty(): c = Q.get_nowait(); say("manual: " + c); await ws.send(json.dumps({"type": c})); cd_t = None
                        if S["auto"] and "error" not in g:
                            if st in ("idle", "finished") and not g.get("arm_busy") and not os.path.exists("/tmp/demo_hold"):
                                if st == "finished" and (fin_t is None or now - fin_t < HOLD): pass
                                elif cd_t is None: cd_t = now; say("start in %d s (drivers: %s)" % (COUNTDOWN, boarded(g) or "none, AI only"))
                                elif now - cd_t >= COUNTDOWN: cd_t = None; say("auto: match_start"); await ws.send(json.dumps({"type": "match_start"})); await asyncio.sleep(2)
                            else: cd_t = None
                            if st == "finished":
                                fin_t = fin_t or now
                                if False: say("auto: match_reset"); await ws.send(json.dumps({"type": "match_reset"})); fin_t = None; await asyncio.sleep(2)
                            else: fin_t = None
                        S["countdown"] = None if cd_t is None else max(0, round(COUNTDOWN - (now - cd_t)))
                        await asyncio.sleep(0.5)
                finally: dr.cancel()
        except Exception as e: S["admin"] = False; say("link to ocean-board lost: %s" % e); await asyncio.sleep(3)


PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>比赛总控</title>
<style>body{font:18px system-ui;margin:0;background:#0b1f2a;color:#eef}#bar{padding:14px 18px;background:#123;font-size:26px;font-weight:700}
.row{padding:10px 18px}button{font-size:22px;padding:16px 22px;margin:6px;border:0;border-radius:12px;color:#fff;background:#1a6}
button.w{background:#c80}button.r{background:#c33}button.g{background:#567}td{padding:4px 12px}#log{font:13px monospace;color:#9bc;white-space:pre-wrap}</style>
<div id=bar>…</div><div class=row id=cars></div>
<div class=row><button onclick="c('match_start')">开赛</button><button class=w onclick="c('match_pause')">暂停</button><button class=w onclick="c('match_resume')">继续</button><button class=r onclick="c('match_finish')">结束</button><button class=g onclick="c('match_reset')">重置</button>
<button class=g id=auto onclick="a()">比赛自动循环</button><button class=g id=show onclick="fetch('/show',{method:'POST',body:JSON.stringify({on:!W})})">机械臂循环</button></div><div class=row id=pinrow><input id=pin type=password inputmode=numeric placeholder="管理密码" style="font-size:22px;padding:14px;border-radius:12px;border:0;width:200px"> <button class=g onclick="fetch('/pin',{method:'POST',body:JSON.stringify({pin:document.getElementById('pin').value})});document.getElementById('pin').value=''">取得管理权限</button></div><div class=row id=arm style="font-size:20px;line-height:1.7;background:#123;border-radius:12px;padding:12px 18px"></div><div class=row id=log></div>
<script>let A=false,W=false;const N={idle:'空闲 · 等待上车',preparing:'准备中',running:'比赛中',paused:'已暂停',finished:'已结束'};
function c(x){fetch('/cmd',{method:'POST',body:JSON.stringify({type:x})})}function a(){fetch('/auto',{method:'POST',body:JSON.stringify({on:!A})})}
async function t(){try{const s=await(await fetch('/s')).json(),g=s.game||{};A=s.auto;
document.getElementById('bar').textContent=(s.hold?'⏸ 标定纸在桌上 · 演示暂停 · ':'')+(s.admin?'':'⚠ 未取得管理权限 · ')+(N[g.match_state]||g.error||'?')+(g.match_state=='running'?' · 剩 '+Math.ceil(g.remaining_s)+' 秒':'')+(s.countdown!=null?' · '+s.countdown+' 秒后自动开赛':'');
document.getElementById('pinrow').style.display=s.admin?'none':'block';W=s.show;document.getElementById('show').textContent='机械臂循环：'+(W?'开 · 臂会动':'关');document.getElementById('show').style.background=W?'#c33':'#567';document.getElementById('auto').textContent='比赛自动循环：'+(A?'开':'关');document.getElementById('auto').style.background=A?'#1a6':'#567';
let h='<table>';for(const[k,v]of Object.entries(g.cars||{}))h+='<tr><td>'+v.display_name+'</td><td>'+(v.online?'在线':'离线')+'</td><td>'+(v.claimed_by?'有人驾驶':v.control_mode)+'</td><td>'+v.score+' 分</td><td>电量 '+(v.battery_pct??'-')+'%</td></tr>';
h+='<tr><td>主持狗</td><td>'+((g.dog||{}).online?'在线':'离线')+'</td></tr></table>';document.getElementById('cars').innerHTML=h;const m=s.arm||{};document.getElementById('arm').innerHTML=m.mode?('<b>机械臂：'+m.mode+'</b><br>回收臂：'+m.piper+'<br>软臂：'+m.a03+'<br>垫子上：'+Object.entries(m.mats||{}).map(x=>x[0]+' '+x[1]).join(' · ')+' ｜ 下一件轮到：'+m.next+(Date.now()/1000-m.t>15?'<br>⚠ 机械臂程序超过 15 秒没更新':'')):'机械臂程序没有状态';document.getElementById('log').textContent=s.log.join('\\n')}catch(e){document.getElementById('bar').textContent='总控未响应'}}
setInterval(t,700);t()</script>"""
OK = {"match_start", "match_pause", "match_resume", "match_finish", "match_reset"}


def arm_now():
    try: return json.load(open("/tmp/arm_now.json"))
    except Exception: return {}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def out(self, b, ct="application/json"):
        self.send_response(200); self.send_header("Content-Type", ct + "; charset=utf-8"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path == "/s": return self.out(json.dumps(dict(S, show=os.path.exists(SHOW), hold=os.path.exists("/tmp/demo_hold"), arm=arm_now()), ensure_ascii=False).encode())
        if self.path.startswith("/rules"): return self.out(open("/opt/arm-station/rules_loop.html", "rb").read(), "text/html")
        self.out(PAGE.encode(), "text/html")
    def do_POST(self):
        a = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0) or 0)) or b"{}")
        if self.path == "/cmd" and a.get("type") in OK: LOOP.call_soon_threadsafe(Q.put_nowait, a["type"])
        if self.path == "/pin": MEM["pin"] = str(a.get("pin", "")).strip()
        if self.path == "/show":
            if a.get("on"): open(SHOW, "w").close()
            elif os.path.exists(SHOW): os.remove(SHOW)
            say("arm loop " + ("on" if a.get("on") else "off"))
        if self.path == "/auto": S["auto"] = bool(a.get("on")); say("auto loop " + ("on" if S["auto"] else "off"))
        self.out(b"{}")


if __name__ == "__main__":
    LOOP = asyncio.new_event_loop(); threading.Thread(target=lambda: ThreadingHTTPServer(("0.0.0.0", 8093), H).serve_forever(), daemon=True).start()
    LOOP.run_until_complete(main())
