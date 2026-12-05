# 统一 WebSocket 核心协议规范 (v1.0)

- **服务端地址**：`ws://192.168.1.221:8765`
- **编码格式**：UTF-8 JSON 文本帧
- **UDP 发现端口**：`8766`（收到 `SPARKBOT_DISCOVER` 后回复 `{"type":"discover_ack","ws_port":8765}`）

为兼容已有 SparkBot v2.0.0 固件，路径 `/` 与 `/ws` 等价于 `/ws/car`；不同角色端点如下：

| 端点路径 | 接入角色 | 说明 |
| --- | --- | --- |
| `/ws` 或 `/ws/car` | 5 台 ESP32 SparkBot (`A1`–`A5`) | 保持与 v2.0.0 固件完全兼容并扩展 `car_id` / `set_car_id` / `shake` / `emotion` |
| `/ws/app` | 4 台 Android 遥控 App | 选择绑定 `A1`–`A4` 后下发遥控指令，接收状态快照 |
| `/ws/arm` | 机械臂服务（PiPER-X & 擎羽 A03） | 接收 RDK 主控异步任务，回报执行状态与结果 |
| `/ws/dog` | Vbot 机器狗 (`192.168.1.116`) | 接收游戏进度联动事件，触发高音量中文语音、屏幕表情、灯效与头部/原地动作 |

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
  > 注：如果小车尚未写入 `car_id`（为空字符串），RDK 会依据 `mac` 在 `board/config/arena.yaml` 中查找分配的 `A1`–`A5`，并自动通过 `set_car_id` 写入小车 NVS。

- **配置回执 `config_ack`**：`{"type": "config_ack", "ok": true, "message": "saved"}`
- **心跳回显 `pong`**：`{"type": "pong", "ts": 1733400000000}`

### 2. RDK 主控 -> 小车

| `type` | 示例 | 说明 |
| --- | --- | --- |
| `move` | `{"type":"move","x":0.35,"y":0.75}` | `x, y ∈ [-1.0, 1.0]`，`(0, 0)` 立即停车 |
| `shake` | `{"type":"shake","emotion":"loving","status":"A1 · SELECTED","message":"Player Ready!"}` | 原地左右轻扭抖动（约 0.46s），同时切换表情与状态提示（选车/得分反馈） |
| `emotion` | `{"type":"emotion","emotion":"laughing","status":"A1 · SCORED","message":"+10 pts","sound":"success"}` | 切换屏幕 64px 表情（`neutral/happy/laughing/loving/cool/thinking/surprised/shocked/sleepy/angry/winking` 等） |
| `speed` | `{"type":"speed","coeff":0.75}` | 速度系数 `[0.2, 1.0]` |
| `light` | `{"type":"light","mode":9}` | 底盘灯效：`2..8` 常规灯效；`9` (`PENALTY` 2Hz 红灯爆闪)；`10` (`RECOVERY` 1Hz 白灯慢闪) |
| `dance` | `{"type":"dance"}` | 触发跳舞动作 |
| `motor_config` | `{"type":"motor_config","left_invert":false,"right_invert":true,"swap_lr":false}` | 电机方向校准 |
| `set_car_id` | `{"type":"set_car_id","car_id":"A1"}` | 将逻辑车号写入小车 NVS `"tank_ctrl"` |
| `set_wifi` | `{"type":"set_wifi","ssid":"OpenNet-2.4G","password":"...","server_host":"192.168.1.221","server_port":8765,"car_id":"A1","reboot":true}` | 配置 Wi-Fi、主控地址与车号 |
| `ping` | `{"type":"ping","ts":1733400000000}` | 链路延迟测速 |

---

## 二、Android App 通道 (`/ws/app`)

### 1. App -> RDK 主控

- **绑定/认领小车 `bind_car`**（仅允许认领玩家车 `A1`–`A4`）：
```json
{"type": "bind_car", "car_id": "A1", "client_name": "phone-1"}
```
- **运动与辅助控制**（携带或默认作用于已绑定的 `car_id`）：
```json
{"type": "move", "car_id": "A1", "x": 0.45, "y": 0.80}
{"type": "speed", "car_id": "A1", "coeff": 0.75}
{"type": "light", "car_id": "A1", "mode": 3}
{"type": "dance", "car_id": "A1"}
{"type": "estop", "car_id": "A1"}
{"type": "match_start", "mode": "2p2ai"}
{"type": "match_pause"}
{"type": "match_resume"}
{"type": "match_reset"}
{"type": "ping", "ts": 1733400000000}
```

### 2. RDK 主控 -> App

- **绑定回执 `bind_ack`**：
```json
{"type": "bind_ack", "ok": true, "car_id": "A1", "message": "bound to A1"}
```
- **周期状态快照 `arena_state`**（5Hz–10Hz 或状态变化时推送）：
```json
{
  "type": "arena_state",
  "ts": 1733400000.12,
  "match_state": "running",
  "scores": {"A": 10, "B": 20, "C": 0, "total": 30},
  "bound_car": "A1",
  "cars": {
    "A1": {
      "role": "player",
      "online": true,
      "battery_pct": 85,
      "rssi": -50,
      "locked": false,
      "pose": {"x": 0.62, "y": 0.41, "yaw_deg": 45.0, "visible": true}
    }
  },
  "arms": {
    "piper_x": {"online": true, "state": "idle"},
    "a03": {"online": true, "state": "idle"}
  }
}
```
- **兼容透传**：若 App 在“直连单车调试模式”直接连小车，协议与通道一完全一致。

---

## 三、机械臂协同通道 (`/ws/arm`)

> 支持**两种连接方式，消息体完全相同**：
> 1. **默认推荐**：机械臂端作为 Client 连入 `ws://192.168.1.221:8765/ws/arm`；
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
    "trash_type": "plastic",
    "target_pose": {"x": 0.65, "y": 0.42, "z": 0.05}
  },
  "timeout_s": 10.0
}
```
  常见 `action` 约定（可在联调中扩展）：
  - `spawn_trash`：按 `trash_type`（`plastic` | `net`）将目标投放到安全避障落点 `target_pose`
  - `home`：回到安全待机位
  - `pick_and_place`：从 `source_pose` / `source_zone` 抓取并放置到 `target_pose` / `target_zone`
  - `sort_trash`：按 `trash_type` / `target_zone`（`A` | `B` | `C`）执行预设分拣动作
  - `open_gripper` / `close_gripper`：夹爪调试
  - `estop`：**最高优先级急停**（无视当前队列，立即停机）
  - `resume`：解除急停恢复待机

- **坐标约定**（当使用 `target_pose` 时）：
  - 默认采用场地世界坐标系：单位 **米 (`m`)**，原点在场地左下角标定码中心，`+X` 向右，`+Y` 向前，`+Z` 向上；角度单位 **度 (`deg`)**。
  - 若机械臂端使用各自基坐标系，请在 `arm_sdk` 适配器中完成 `world -> arm_base` 外参变换，保持主控协议统一。

---

## 四、机器狗反馈通道 (`/ws/dog` · Vbot `192.168.1.116`)

- **机器狗上线注册 `dog_register`**：`{"type": "dog_register", "dog_id": "vbot", "loco_action": "RL_TROT"}`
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
