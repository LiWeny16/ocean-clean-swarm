from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Callable

from ocean_board.config import AppConfig

logger = logging.getLogger(__name__)


def render_dashboard_html(ws_port: int) -> str:
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>蓝色循环 · Ocean Clean Swarm 裁判大屏</title>
<style>
  :root {{
    --bg: #07131f;
    --panel: rgba(11, 29, 46, 0.9);
    --border: rgba(56, 189, 248, 0.25);
    --cyan: #38bdf8;
    --teal: #2dd4bf;
    --amber: #f59e0b;
    --rose: #f43f5e;
    --text: #e2e8f0;
    --muted: #94a3b8;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: radial-gradient(circle at 20% 20%, #0d2b45 0%, var(--bg) 65%);
    color: var(--text);
    min-height: 100vh;
    padding: 16px;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }}
  header {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 12px;
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 12px 18px;
  }}
  .title {{ display: flex; align-items: center; gap: 12px; }}
  .title h1 {{ font-size: 20px; font-weight: 800; letter-spacing: .5px; color: #f8fafc; }}
  .badge {{
    padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 700;
    background: rgba(56,189,248,0.16); color: var(--cyan); border: 1px solid var(--border);
  }}
  .badge.running {{ background: rgba(45,212,191,0.18); color: var(--teal); border-color: rgba(45,212,191,0.45); }}
  .badge.penalty {{ background: rgba(244,63,94,0.2); color: var(--rose); border-color: rgba(244,63,94,0.5); }}
  .timer {{
    font-variant-numeric: tabular-nums;
    font-size: 32px; font-weight: 900; color: #fff;
    background: rgba(15, 23, 42, 0.8); padding: 4px 16px; border-radius: 10px;
    border: 1px solid var(--border);
  }}
  .controls {{ display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }}
  button, select {{
    border: 1px solid var(--border); border-radius: 10px;
    padding: 8px 14px; font-size: 13px; font-weight: 700; cursor: pointer;
    background: rgba(15, 23, 42, 0.9); color: var(--text);
  }}
  button.primary {{ background: #0284c7; border-color: #38bdf8; color: #fff; }}
  button.warn {{ background: #d97706; border-color: #fbbf24; color: #fff; }}
  button.danger {{ background: #be123c; border-color: #fb7185; color: #fff; }}
  button:hover {{ filter: brightness(1.12); }}
  main {{
    display: grid;
    grid-template-columns: 1.55fr 1fr;
    gap: 14px;
    flex: 1;
  }}
  @media (max-width: 1050px) {{ main {{ grid-template-columns: 1fr; }} }}
  .card {{
    background: var(--panel); border: 1px solid var(--border); border-radius: 14px;
    padding: 14px; display: flex; flex-direction: column; gap: 12px;
  }}
  .card h2 {{ font-size: 14px; text-transform: uppercase; letter-spacing: .8px; color: var(--muted); }}
  canvas {{
    width: 100%; aspect-ratio: 2 / 1; background: #041e33;
    border-radius: 10px; border: 1px solid rgba(56,189,248,0.35);
  }}
  .stats-grid {{
    display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px;
  }}
  .stat-box {{
    background: rgba(15,23,42,0.75); border: 1px solid rgba(148,163,184,0.16);
    border-radius: 10px; padding: 10px; text-align: center;
  }}
  .stat-box .val {{ font-size: 22px; font-weight: 800; color: var(--cyan); }}
  .stat-box .lbl {{ font-size: 11px; color: var(--muted); margin-top: 2px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ padding: 8px 6px; text-align: left; border-bottom: 1px solid rgba(148,163,184,0.12); }}
  th {{ color: var(--muted); font-weight: 600; font-size: 11px; text-transform: uppercase; }}
  .pill {{
    display: inline-block; padding: 2px 7px; border-radius: 6px; font-size: 11px; font-weight: 700;
  }}
  .pill-ok {{ background: rgba(45,212,191,0.15); color: var(--teal); }}
  .pill-pen {{ background: rgba(244,63,94,0.22); color: #fda4af; }}
  .pill-rec {{ background: rgba(248,250,252,0.16); color: #f8fafc; }}
  .pill-off {{ background: rgba(100,116,139,0.2); color: var(--muted); }}
</style>
</head>
<body>
<header>
  <div class="title">
    <h1>蓝色循环 · Ocean Clean Swarm</h1>
    <span id="wsBadge" class="badge">WS 连接中...</span>
    <span id="stateBadge" class="badge">IDLE</span>
  </div>
  <div id="timer" class="timer">100.0s</div>
  <div class="controls">
    <select id="modeSelect">
      <option value="2p2ai">2 真人 + 2 AI + 洋流A5</option>
      <option value="3p1ai">3 真人 + 1 AI + 洋流A5</option>
      <option value="4p0ai">4 真人 + 洋流A5</option>
    </select>
    <button class="primary" onclick="sendCmd('match_start', {{mode: document.getElementById('modeSelect').value}})">开始比赛</button>
    <button class="warn" onclick="sendCmd('match_pause')">暂停</button>
    <button onclick="sendCmd('match_resume')">继续</button>
    <button class="danger" onclick="sendCmd('match_reset')">重置</button>
    <button onclick="sendCmd('dog_react', {{event:'cheer'}})">机械狗欢呼</button>
  </div>
</header>

<main>
  <section class="card">
    <h2>180 × 90 cm 竞技海图 (实时位姿 · 岛屿 · 漩涡 · ABC计分区 · 垃圾目标)</h2>
    <canvas id="arena" width="900" height="450"></canvas>
    <div class="stats-grid">
      <div class="stat-box"><div id="statTotal" class="val">0</div><div class="lbl">总清理得分</div></div>
      <div class="stat-box"><div id="statPlastic" class="val">0</div><div class="lbl">塑料瓶 (×1)</div></div>
      <div class="stat-box"><div id="statNet" class="val">0</div><div class="lbl">废弃渔网 (×2)</div></div>
      <div class="stat-box"><div id="statBonus" class="val">0</div><div class="lbl">高奖励方块 (×4)</div></div>
    </div>
  </section>

  <section class="card">
    <h2>实时个人积分榜与车辆状态</h2>
    <table>
      <thead>
        <tr>
          <th>车号</th><th>角色</th><th>得分</th><th>塑料/渔网/奖</th><th>处罚灯效</th><th>链路</th>
        </tr>
      </thead>
      <tbody id="carRows"></tbody>
    </table>
    <div id="dogStatus" style="font-size:12px;color:var(--muted);margin-top:auto;">Vbot 机械狗: 检测中...</div>
  </section>
</main>

<script>
const WS_URL = `ws://${{window.location.hostname || "127.0.0.1"}}:{ws_port}/ws/app`;
let ws = null;
let latest = null;

const ISLANDS = [
  {{name: "I1 岛礁", x0: 0.34, y0: 0.3975, x1: 0.445, y1: 0.5025}},
  {{name: "I2 上中", x0: 0.82, y0: 0.58,   x1: 0.88,  y1: 0.64}},
  {{name: "I3 下中", x0: 0.82, y0: 0.24,   x1: 0.88,  y1: 0.30}},
  {{name: "I4 主岛", x0: 1.30, y0: 0.38,   x1: 1.44,  y1: 0.52}},
];
const ZONES = [
  {{name: "A×1", x0: 1.46, y0: 0.58, x1: 1.78, y1: 0.84, color: "rgba(56,189,248,0.18)"}},
  {{name: "A×1", x0: 1.46, y0: 0.06, x1: 1.78, y1: 0.38, color: "rgba(56,189,248,0.18)"}},
  {{name: "B×2", x0: 1.51, y0: 0.11, x1: 1.73, y1: 0.33, color: "rgba(45,212,191,0.22)"}},
  {{name: "C×3", x0: 1.55, y0: 0.15, x1: 1.69, y1: 0.29, color: "rgba(250,204,21,0.26)"}},
];

function connectWs() {{
  ws = new WebSocket(WS_URL);
  ws.onopen = () => {{
    document.getElementById("wsBadge").textContent = "WS 已连接";
    document.getElementById("wsBadge").className = "badge running";
  }};
  ws.onclose = () => {{
    document.getElementById("wsBadge").textContent = "WS 断开重试...";
    document.getElementById("wsBadge").className = "badge penalty";
    setTimeout(connectWs, 1500);
  }};
  ws.onmessage = (ev) => {{
    const msg = JSON.parse(ev.data);
    if (msg.type === "arena_state") {{
      latest = msg;
      renderUI(msg);
      drawArena(msg);
    }}
  }};
}}

function sendCmd(type, extra = {{}}) {{
  if (ws && ws.readyState === WebSocket.OPEN) {{
    ws.send(JSON.stringify({{type, ...extra}}));
  }}
}}

function renderUI(s) {{
  document.getElementById("timer").textContent = `${{Number(s.remaining_s ?? 100).toFixed(1)}}s`;
  const st = (s.match_state || "idle").toUpperCase();
  const sb = document.getElementById("stateBadge");
  sb.textContent = st;
  sb.className = "badge " + (st === "RUNNING" ? "running" : "");

  document.getElementById("statTotal").textContent = s.scores?.total ?? 0;
  document.getElementById("statPlastic").textContent = s.recycled_counts?.plastic ?? 0;
  document.getElementById("statNet").textContent = s.recycled_counts?.net ?? 0;
  document.getElementById("statBonus").textContent = s.recycled_counts?.bonus ?? 0;

  const dogOnline = s.dog?.online ? "在线欢呼/解说就绪" : "离线 (等待 /ws/dog)";
  document.getElementById("dogStatus").textContent = `Vbot 机械狗: ${{dogOnline}} | 上次事件: ${{s.dog?.last_event || "-"}}`;

  const tbody = document.getElementById("carRows");
  tbody.innerHTML = "";
  const board = s.leaderboard || [];
  const rows = board.length ? board : Object.entries(s.cars || {{}}).map(([id, c]) => ({{car_id: id, ...c}}));
  for (const c of rows) {{
    const pen = c.penalty_state || "NORMAL";
    const penCls = pen === "PENALTY" ? "pill-pen" : (pen === "RECOVERY" ? "pill-rec" : "pill-ok");
    const penTxt = pen === "PENALTY" ? "PENALTY 红闪锁车" : (pen === "RECOVERY" ? "RECOVERY 白闪半速" : "NORMAL 正常");
    const roleMap = {{player: "真人玩家", ai_safe: "AI 稳健", ai_risky: "AI 冒险", ai_current: "洋流捣乱"}};
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td><b>${{c.car_id}}</b></td>
      <td>${{roleMap[c.role] || c.role}}</td>
      <td><b style="color:var(--cyan)">${{c.score ?? 0}}</b></td>
      <td>${{c.plastic ?? c.plastic_count ?? 0}} / ${{c.net ?? c.net_count ?? 0}} / ${{c.bonus ?? c.bonus_count ?? 0}}</td>
      <td><span class="pill ${{penCls}}">${{penTxt}}</span></td>
      <td><span class="pill ${{c.online ? 'pill-ok' : 'pill-off'}}">${{c.online ? '在线' : '离线'}}</span></td>
    `;
    tbody.appendChild(tr);
  }}
}}

function drawArena(s) {{
  const cv = document.getElementById("arena");
  const ctx = cv.getContext("2d");
  const W = cv.width, H = cv.height;
  const sx = W / 1.80, sy = H / 0.90;
  const cyPx = (wy) => (0.90 - wy) * sy;
  ctx.clearRect(0, 0, W, H);

  // Grid lines every 20cm
  ctx.strokeStyle = "rgba(56,189,248,0.08)";
  ctx.lineWidth = 1;
  for (let x = 0; x <= 1.80; x += 0.20) {{
    ctx.beginPath(); ctx.moveTo(x*sx, 0); ctx.lineTo(x*sx, H); ctx.stroke();
  }}
  for (let y = 0; y <= 0.90; y += 0.15) {{
    ctx.beginPath(); ctx.moveTo(0, cyPx(y)); ctx.lineTo(W, cyPx(y)); ctx.stroke();
  }}

  // Top/Bottom Buoys
  ctx.fillStyle = "rgba(244,63,94,0.20)";
  ctx.fillRect(0, 0, W, 0.04*sy);
  ctx.fillRect(0, cyPx(0.04), W, 0.04*sy);

  // Harbor
  ctx.fillStyle = "rgba(16,185,129,0.18)";
  ctx.strokeStyle = "rgba(16,185,129,0.55)";
  ctx.fillRect(0, cyPx(0.73), 0.14*sx, 0.56*sy);
  ctx.strokeRect(0, cyPx(0.73), 0.14*sx, 0.56*sy);

  // Scoring Zones
  for (const z of ZONES) {{
    ctx.fillStyle = z.color;
    ctx.strokeStyle = "rgba(226,232,240,0.45)";
    ctx.fillRect(z.x0*sx, cyPx(z.y1), (z.x1-z.x0)*sx, (z.y1-z.y0)*sy);
    ctx.strokeRect(z.x0*sx, cyPx(z.y1), (z.x1-z.x0)*sx, (z.y1-z.y0)*sy);
    ctx.fillStyle = "#e2e8f0";
    ctx.font = "bold 11px sans-serif";
    ctx.fillText(z.name, z.x0*sx + 4, cyPx(z.y1) + 14);
  }}

  // Whirlpool
  ctx.save();
  ctx.beginPath();
  ctx.ellipse(0.42*sx, cyPx(0.70), 0.16*sx, 0.07*sy, 0, 0, Math.PI*2);
  ctx.fillStyle = "rgba(244,63,94,0.22)";
  ctx.fill();
  ctx.strokeStyle = "#fb7185";
  ctx.setLineDash([5, 4]);
  ctx.stroke();
  ctx.restore();

  // Islands
  for (const isl of ISLANDS) {{
    ctx.fillStyle = "#475569";
    ctx.strokeStyle = "#cbd5e1";
    ctx.fillRect(isl.x0*sx, cyPx(isl.y1), (isl.x1-isl.x0)*sx, (isl.y1-isl.y0)*sy);
    ctx.strokeRect(isl.x0*sx, cyPx(isl.y1), (isl.x1-isl.x0)*sx, (isl.y1-isl.y0)*sy);
  }}

  // PiPER-X pedestal
  ctx.fillStyle = "rgba(245,158,11,0.3)";
  ctx.fillRect(0.815*sx, cyPx(0.535), 0.17*sx, 0.17*sy);

  // Trash items
  for (const t of (s.trash_items || [])) {{
    ctx.beginPath();
    ctx.arc(t.x*sx, cyPx(t.y), t.type === "bonus" ? 9 : (t.type === "net" ? 7 : 5), 0, Math.PI*2);
    ctx.fillStyle = t.type === "bonus" ? "#facc15" : (t.type === "net" ? "#fb923c" : "#38bdf8");
    ctx.fill();
    ctx.strokeStyle = "#0f172a";
    ctx.stroke();
  }}

  // Cars A1-A5
  const colors = {{A1: "#22d3ee", A2: "#4ade80", A3: "#a78bfa", A4: "#f472b6", A5: "#fbbf24"}};
  for (const [cid, c] of Object.entries(s.cars || {{}})) {{
    const px = (c.pose?.x ?? 0.07) * sx;
    const py = cyPx(c.pose?.y ?? 0.45);
    ctx.save();
    ctx.translate(px, py);
    ctx.beginPath();
    ctx.arc(0, 0, 12, 0, Math.PI*2);
    ctx.fillStyle = c.penalty_state === "PENALTY" ? "#f43f5e" : (colors[cid] || "#e2e8f0");
    ctx.fill();
    ctx.lineWidth = c.online ? 3 : 1;
    ctx.strokeStyle = c.online ? "#fff" : "#64748b";
    ctx.stroke();
    ctx.fillStyle = "#041e33";
    ctx.font = "bold 10px sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(cid, 0, 0);
    ctx.restore();
  }}
}}

connectWs();
</script>
</body>
</html>
"""


class DashboardServer:
    """Lightweight asyncio HTTP server serving the 《蓝色循环》 referee & spectator UI."""

    def __init__(
        self,
        config: AppConfig,
        state_provider: Callable[[str | None], dict[str, Any]],
    ) -> None:
        self._config = config
        self._state_provider = state_provider
        self._server: asyncio.AbstractServer | None = None

    async def start(self) -> None:
        self._server = await asyncio.start_server(
            self._handle_client,
            self._config.network.ws_host,
            self._config.network.web_port,
        )
        logger.info(
            "Referee Web Dashboard listening on http://%s:%d",
            self._config.network.ws_host,
            self._config.network.web_port,
        )

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            raw_line = await asyncio.wait_for(reader.readline(), timeout=3.0)
            if not raw_line:
                return
            parts = raw_line.decode("utf-8", errors="ignore").split()
            path = parts[1] if len(parts) >= 2 else "/"
            # Drain HTTP headers
            while True:
                line = await asyncio.wait_for(reader.readline(), timeout=2.0)
                if not line or line in (b"\r\n", b"\n"):
                    break

            if path.startswith("/api/state"):
                body = json.dumps(self._state_provider(None), ensure_ascii=False).encode("utf-8")
                ctype = "application/json; charset=utf-8"
            else:
                body = render_dashboard_html(self._config.network.ws_port).encode("utf-8")
                ctype = "text/html; charset=utf-8"

            headers = (
                "HTTP/1.1 200 OK\r\n"
                f"Content-Type: {ctype}\r\n"
                f"Content-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
            writer.write(headers + body)
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
