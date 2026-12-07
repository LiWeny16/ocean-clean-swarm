# 统一 WebSocket 核心协议规范 (v2.0)

- **服务端地址**：`ws://192.168.1.117:8765`
- **编码格式**：UTF-8 JSON 文本帧
- **UDP 发现端口**：`8766`（收到 `SPARKBOT_DISCOVER` 后回复 `{"type":"discover_ack","ws_port":8765}`）

为兼容已有 SparkBot v2.0.0 固件，路径 `/` 与 `/ws` 等价于 `/ws/car`；不同角色端点如下：

| 端点路径 | 接入角色 | 说明 |
| --- | --- | --- |
| `/ws` 或 `/ws/car` | 4 台 ESP32 SparkBot (`A1`–`A4`) | 保持与 v2.0.0 固件完全兼容并扩展 `car_id` / `set_car_id` / `shake` / `emotion` |
| `/ws/app` | 4 台 Android 遥控 App / 网页扫码玩家端 (`/play`) | 选择绑定 `A1`–`A4` 后下发遥控指令，接收状态快照（受 `lan_only` 内网校验保护） |
| `/ws/arm` | 机械臂服务（PiPER-X & 擎羽 A03） | 接收 RDK 主控异步任务，回报执行状态与结果 |
| `/ws/dog` | Vbot 机器狗 (`192.168.1.118`) | 接收游戏进度联动事件，触发中文播报、比赛配乐、屏幕表情与灯效 |

---

## 一、小车通道 (`/ws` / `/ws/car`)

### 1. 小车 -> RDK 主控

- **周期遥测 `telemetry`**（建连立即发一次，之后每 `1000ms` 一次）：
```json
{
  "type": "telemetry",
  "version": "2.0.0",
  "board": "esp-sparkbot",
  "car_id": "A1",
  "mac": "cc:68:c7:a1:24:40",
  "ssid": "OpenNet-2.4G",
  "rssi": -50,
  "ip": "192.168.1.101",
  "free_sram": 135815,
  "battery_pct": 85,
  "charging": false,
  "chassis_online": true,
  "light_mode": 2,
  "motor_cfg": 2,
  "uptime_s": 42
}
```
  > 注：如果小车尚未写入 `car_id`（为空字符串），RDK 会依据 `mac` 在 `board/config/arena.yaml` 中查找分配的 `A1`–`A4`，并自动通过 `set_car_id` 写入小车 NVS。

- **配置回执 `config_ack`**：`{"type": "config_ack", "ok": true, "message": "saved"}`
- **心跳回显 `pong`**：`{"type": "pong", "ts": 1733400000000}`

### 2. RDK 主控 -> 小车

| `type` | 示例 | 说明 |
| --- | --- | --- |
| `move` | `{"type":"move","x":0.35,"y":0.75}` | `x, y ∈ [-1.0, 1.0]`，`(0, 0)` 立即停车 |
| `shake` | `{"type":"shake","emotion":"loving","status":"A1 · SELECTED","message":"Player Ready!"}` | 原地左右轻扭抖动（约 0.46s），同时切换表情与状态提示（选车/得分反馈） |
| `emotion` | `{"type":"emotion","emotion":"laughing","status":"A1 · SCORED","message":"+10 pts","sound":"success"}` | 切换 SparkBot 头屏的[动态表情](../../assets/digua-face/README.md)（`neutral/happy/laughing/loving/cool/thinking/surprised/shocked/sleepy/angry/winking` 等） |
| `speed` | `{"type":"speed","coeff":0.75}` | 速度系数 `[0.2, 1.0]` |
| `light` | `{"type":"light","mode":9}` | 底盘灯效：`2..8` 常规灯效；`9` (`PENALTY` 2Hz 红灯爆闪)；`10` (`IMMUNE` 1Hz 白灯慢闪) |
| `dance` | `{"type":"dance"}` | 触发跳舞动作 |
| `motor_config` | `{"type":"motor_config","left_invert":false,"right_invert":true,"swap_lr":false}` | 电机方向校准 |
| `set_car_id` | `{"type":"set_car_id","car_id":"A1"}` | 将逻辑车号写入小车 NVS `"tank_ctrl"` |
| `set_wifi` | `{"type":"set_wifi","ssid":"OpenNet-2.4G","password":"...","server_host":"192.168.1.117","server_port":8765,"car_id":"A1","reboot":true}` | 配置 Wi-Fi、主控地址与车号 |
| `ping` | `{"type":"ping","ts":1733400000000}` | 链路延迟测速 |

---

## 二、Android App 与管理员通道 (`/ws/app`)

v2 不兼容旧垃圾枚举和倍率：删除 `plastic/net/bonus`、`multiplier`、`ai_current`，统一为 `foam/bottle_cap/fishing_net`、固定分类积分与四台车 A1–A4。更新主控时应同时更新手机 App 和机械臂适配器。

### 玩家消息

```json
{"type":"bind_car","car_id":"A1","client_name":"phone-1"}
{"type":"move","x":0.45,"y":0.80}
{"type":"unbind_car"}
{"type":"ping","ts":1733400000000}
```

通用 Demo 采用开放接管模式，服务器给未认领的车分配 AI。手机预览车辆时不发送绑定，登船时发送绑定请求，收到成功的绑定回包后进入驾驶舱。每个会话只控制自己绑定的车，同名客户端也分别认领。主控先归零再交接，离开、退后台或断线时释放席位，由 AI 补位。主控在新玩家成功登船时调用 Vbot 的开心反馈。松杆和命令超时会停止当前小车。驾驶舱红色急停发送带 `car_id` 的 `estop`，停止绑定小车并锁住机器狗主持模式。未登船的 App 可发不带 `car_id` 的 `{"type":"estop"}`，急停只作用于机器狗。

### 驾驶舱开赛

S100 在每份状态中广播 `lobby`。首位成功登船且仍占席的玩家可发送 `{"type":"player_start"}`，单人即可开赛。其他会话收到 `{"type":"match_ack","cmd":"player_start","ok":false,"message":"只有首位登船的船长可以开赛"}`。船长离船或断线后按原登船顺序递补，同一会话换船保留顺序。多部手机同时点击或重复点击只会启动一局。全场急停后由裁判复位。

### 管理员验证与管理消息

```json
{"type":"admin_login","pin":"由管理员输入"}
```

服务器使用环境变量 `OCEAN_ADMIN_PIN` 校验，未配置拒绝授权；回包 `{"type":"admin_ack","ok":true}`。权限绑定 WebSocket 会话，重连后重新登录，失败后至少等待 2 秒。PIN 不进入状态快照。未登录发送管理命令返回 `{"type":"error","code":"admin_required"}`。

```json
{"type":"match_start","mode":"open"}
{"type":"match_pause"}
{"type":"match_resume"}
{"type":"match_finish"}
{"type":"match_reset"}
{"type":"estop_all"}
{"type":"set_car_role","car_id":"A3","role":"ai_safe"}
{"type":"set_game_params","duration_s":100}
{"type":"arm_spawn"}
```

`mode` 支持 `open`、`2p2ai`、`3p1ai`、`4p0ai`。`open` 允许接管任意空位，空位由 AI 补上。`role`：`player / ai_safe / ai_risky`。角色与时长只能在 idle/finished 修改，时长范围 10–600 秒。`arm_spawn` 仅在暂停且机械臂空闲时补投每类 1 件。`estop_all` 锁住四台小车、停止机械臂并锁住机器狗主持模式。机器狗由管理页的 `dog_resume` 单独恢复。机械臂长任务不会阻塞同一管理连接接收急停。补投过程中再次发送 `match_pause` 或 `estop_all` 会取消该批次剩余动作。确认机械臂待机并复位比赛后才能重新开始。

玩家登船后可在待开赛 `idle` 和比赛中 `running` 手动开车。赛前练车压入危险区同样红闪罚停三秒，再获得三秒无敌。赛前警告不累计，计时与计分保持待命，开赛准备投放道具时主控先停车。未认领的车在赛前保持待命。

运动坐标约定：`move.x > 0` 向右转（顺时针），`move.y > 0` 向前。世界坐标 `yaw_deg` 则逆时针为正，AI 必须转换转向符号；底盘采用左轮 `y + x`、右轮 `y - x` 的差速混合。

回包 `match_ack` 含 `ok`、`cmd`、`match_state`、`message`；开始失败保持暂停并返回原因。`speed/light/dance/motor_config/shake/emotion/game_event/dog_react` 属于管理命令。底盘动作还受锁车与惩罚限制。

### 状态快照

以下示例只展开 A1，实际 `cars` 与 `leaderboard` 包含四台车：

```json
{
  "type":"arena_state","protocol_version":2,"ts":1733400000.12,
  "match_state":"running","elapsed_s":17.5,"remaining_s":82.5,
  "scores":{"A":2,"B":4,"C":6,"total":12},
  "recycled_counts":{"foam":1,"bottle_cap":1,"fishing_net":1},
  "leaderboard":[{"car_id":"A1","role":"player","score":12,"foam":1,"bottle_cap":1,"fishing_net":1,"total_items":3,"rank":1,"penalty_state":"NORMAL","online":true}],
  "bound_car":"A1","lobby":{"boarded":1,"capacity":4,"host_car":"A1"},
  "cars":{"A1":{"role":"player","control_mode":"human","joinable":false,"claimed_by":"phone-1","online":true,"locked":false,"score":12,"foam_count":1,"bottle_cap_count":1,"fishing_net_count":1,"penalty_state":"NORMAL","penalty_remaining_s":0,"speed_cap":1.0,"pose":{"x":0.62,"y":0.41,"yaw_deg":45.0,"visible":true}}},
  "trash_items":[{"uid":"T1","type":"fishing_net","x":1.58,"y":0.31,"zone":"C_bot","potential_points":6,"last_pusher":"A1","scored":true}],
  "arm_busy":false,"last_error":"",
  "arms":{"piper_x":{"online":true,"state":"idle"},"a03":{"online":false,"state":"offline"}}
}
```

每台车的 `control_mode` 由主控发布，取值 `human`、`ai` 或 `waiting`。`joinable` 表示该席位可认领，`claimed_by` 标识当前船长。每个会话的 `bound_car` 是主控确认的绑定。比赛阶段 `match_state` 为 idle/preparing/running/paused/finished。`lobby.boarded` 为已认领席位数，`capacity` 为总席位数，空席时 `host_car` 为 null。车辆 `penalty_state` 可为 NORMAL、PENALTY、IMMUNE、ELIMINATED，`penalty_count` 是该车本局警告数。`potential_points` 是当前中心位置的正确分类分值，错区或区外为 0，不代表已经结算。`rank` 按积分、回收数排序，可并列（例如 1,1,3,4）。

世界坐标仍为左下角原点、米、Y 向上；与印刷 JSON 的转换及边界约定见 [地图说明](../maps/blue-cycle/README.md)。前两次触险各红闪罚停 3 秒，再白闪、全速无敌 3 秒。无敌期满仍压线就再判，第三次触险锁车至本局结束。

---

## 三、机械臂协同通道 (`/ws/arm`)

> 支持**两种连接方式，消息体完全相同**：
> 1. **默认推荐**：机械臂端作为 Client 连入 `ws://192.168.1.117:8765/ws/arm`；
> 2. **可选模式**：机械臂队友在自己设备起 WS Server，RDK 配置 `arm.mode = "client"` 后主动连入。

### 1. 机械臂端注册与状态上报 -> RDK 主控

- **上线注册 `arm_register`**（支持一个进程管两台臂，也支持两台臂各开一个连接）：
```json
{
  "type": "arm_register",
  "arms": ["piper_x", "a03"],
  "version": "1.0.0"
}
```
- **周期/事件状态 `arm_state`**：
```json
{
  "type": "arm_state",
  "arm_id": "piper_x",
  "state": "idle",
  "current_task_id": null,
  "error": null
}
```
  `state` 枚举：`"idle"` | `"busy"` | `"error"` | `"estopped"`

- **任务即时受理回执 `arm_ack`**（收到指令后立即发送）：
```json
{
  "type": "arm_ack",
  "task_id": "task-0001",
  "arm_id": "piper_x",
  "accepted": true,
  "message": "started"
}
```

- **任务完成结果 `arm_result`**：
```json
{
  "type": "arm_result",
  "task_id": "task-0001",
  "arm_id": "piper_x",
  "status": "succeeded",
  "message": "placed into zone B",
  "duration_s": 2.4
}
```
  `status` 枚举：`"succeeded"` | `"failed"` | `"canceled"`

### 2. RDK 主控 -> 机械臂端

- **执行任务 `arm_command`**：
```json
{
  "type": "arm_command",
  "task_id": "task-0001",
  "arm_id": "piper_x",
  "action": "spawn_trash",
  "params": {
    "trash_type": "foam",
    "target_pose": {"x": 0.65, "y": 0.42, "z": 0.05}
  },
  "timeout_s": 10.0
}
```
  常见 `action` 约定（可在联调中扩展）：
  - `spawn_trash`：按 `trash_type`（`foam` | `bottle_cap` | `fishing_net`）将目标投放到安全避障落点 `target_pose`
  - `home`：回到安全待机位，必须确认执行完成后才返回 succeeded；主控收到该结果才解锁车辆并开始/继续计时
  - `pick_and_place`：从 `source_pose` / `source_zone` 抓取并放置到 `target_pose` / `target_zone`
  - `sort_trash`：按 `trash_type` / `target_zone`（`A_top` | `A_bot` | `B_bot` | `C_bot`）执行预设分拣动作
  - `open_gripper` / `close_gripper`：夹爪调试
  - `estop`：**最高优先级急停**（无视当前队列，立即停机）
  - `resume`：解除急停恢复待机

- **坐标约定**（当使用 `target_pose` 时）：
  - 默认采用场地世界坐标系：单位 **米 (`m`)**，原点在地图左下角，默认与左下角标定码中心重合，`+X` 向右，`+Y` 向前，`+Z` 向上；角度单位 **度 (`deg`)**。
  - 若机械臂端使用各自基坐标系，请在 `arm_sdk` 适配器中完成 `world -> arm_base` 外参变换，保持主控协议统一。

---

## 四、机器狗反馈通道 (`/ws/dog` · Vbot `192.168.1.118`)

- 常驻主持 Worker 以 `{"type":"dog_register","dog_id":"vbot","loco_action":"RL_TROT","host_control":true}` 注册。`loco_action` 取自狗机实际报告。
- 主控发 `{"type":"dog_control","action":"sync"}` 同步初始状态，或发 `stop`、`resume` 急停和恢复。狗端立即处理控制消息，并以 `{"type":"dog_control_ack","action":"stop","stopped":true}` 回传状态。急停跨重连保持，管理员发 `dog_resume` 并收到狗端确认后恢复收音、播报与配乐。机身运动锁独立保持。普通断线重连由 `sync` 恢复主持。
- **RDK 下发游戏进度反馈 `dog_react`**（同时支持从 `/ws/app` 触发测试）：
```json
{
  "type": "dog_react",
  "req_id": "dog-1234abcd",
  "event": "taunt",
  "emotion_mode": 43,
  "led_rgb": [255, 130, 0],
  "led_mode": 5,
  "motion": "shake_head",
  "text": "你行不行呀，不行让我来玩！",
  "volume": 95,
  "allow_locomotion": true
}
```
  内置事件预设：`welcome`（欢迎）、`cheer` / `scored`（欢呼夸奖）、`victory`（全员胜利）、`sad` / `penalty`（伤心/扣分）、`taunt`（轻微嘲讽摇头）。
### 分类结算与玩家反馈

每辆车的 `arena_state.cars[car_id].recycle_awards` 保留本局最近 16 次已结算回收。每项含 `id`（例如 `T7`）、`trash_type`、`zone`（例如 `B_bot`）和 `points`。同一跟踪 ID 结算一次，整局复位时清空。手机首次绑定或重连以当前积分为起点，之后只对本车新增积分震动并显示类别、区域和加分。机器狗按同一份裁判记录报分并庆祝，旧款语音桥接收 `scored` 事件。

### X5 A03 比赛姿态

A03 用 `{"type":"arm_register","arms":["a03"],"capabilities":["game_pose"]}` 注册。注册确认的 `arms` 列出实际取得的设备。S100 仅向该会话发送 `{"type":"arm_game_phase","arm_id":"a03","phase":"ready"}`，阶段切换及每 0.5 秒重发。ready 对应待赛、准备和结算，playing 对应比赛运行，hold 对应暂停、急停。X5 超过 1.5 秒没有阶段消息便停止动作，重复消息不会重启动作。失去实机反馈时停止，空夹爪且已在本地使能时才执行。
