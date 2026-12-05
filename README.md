# Ocean Clean Swarm (海洋垃圾分类回收竞赛系统)

基于 **地瓜 RDK S100 (`192.168.1.221`)** 唯一主控、**Orbbec Gemini 335** 顶部视觉定位、**5 台 ESP32 Tank Spark 小车 (`A1`–`A5`)**、**4 台 Android 遥控端** 以及 **双机械臂协同（松灵 PiPER-X + 擎羽 A03）** 的比赛基础框架仓库。

## 游戏机制概览

- 场地内分布海洋垃圾，并划分 **A / B / C** 三个垃圾分类回收区域。
- **5 台 SparkBot 小车（固件完全一致，通过 ID `A1`–`A5` 区分）**：
  - **`A1`–`A4`（4 台玩家车）**：由 4 台 Android 设备通过 App 单独绑定控制，将海洋垃圾推入对应的 A / B / C 区域得分。
  - **`A5`（1 台 AI Bot 车）**：完全由 RDK S100 主控 AI 策略自动调度控制。
- **顶部视觉全局感知**：Gemini 335（或顶置摄像头）识别每台小车顶部 **2cm × 2cm** ArUco 标识（`A1`–`A5` 位置与朝向）、海洋垃圾位置/类别及 A/B/C 区域边界。
- **双机械臂协同**：由机械臂队友通过统一的 **WebSocket 核心协议** 与 RDK 主控对接，协同完成 A/B/C 区或分拣工位的抓取/分类动作。

## 仓库目录结构

```text
ocean-clean-swarm/
├── board/                  # 【唯一主控端】地瓜 RDK S100 (192.168.1.221) Python (uv) 工程
├── arm_sdk/                # 【机械臂队友开发】独立 Python (uv) WebSocket 客户端/服务端骨架与 Mock
├── dog_sdk/                # 【机器狗反馈端】Vbot (192.168.1.116) ROS2 + WebSocket 语音/表情/动作桥接
├── app/                    # 【App 上位机】Android Kotlin Jetpack Compose 遥控端 (绑定 A1~A4)
├── firmware/               # 【ESP32 固件】5 台小车纯本地化统一固件 (sparkbot_head + tracked_chassis)
├── docs/                   # 系统架构与 WebSocket 通信协议、顶置二维码说明
└── assets/                 # 机械结构件 (CAD) 等公共资产
```

> 职责严格分层：**`board/`（地瓜开发板）** 与 **`app/`（Android App）**、**`arm_sdk/`（机械臂侧）**、**`firmware/`（小车固件）** 完全独立目录存放，通过 [WebSocket 核心协议](docs/protocols/ws-protocol.md) 协同。

## 统一开发环境与网络约定

| 项目 | 约定值 | 说明 |
| --- | --- | --- |
| **唯一主控板** | 地瓜 RDK S100 | 团队所有人基于同一台板子联调 |
| **主控 IP / SSH** | `192.168.1.221` (`root` / `root`) | Ubuntu 22.04 aarch64，Python 3.10 + `uv` |
| **无线网络 (2.4G)** | SSID: `OpenNet-2.4G` / 密码: `454888395` | ESP32 小车与 Android 手机统一接入 |
| **OpenWrt 网关** | `192.168.1.1` | 全场设备位于同一 `192.168.1.0/24` 网段 |
| **Vbot 机器狗** | `192.168.1.116` (`vbot` / `vbot`) | 固定 IP，通过 `/ws/dog` 播报游戏情绪语音与动作 |
| **核心 WS Hub** | `ws://192.168.1.221:8765` | 统一承载 `/ws/car`、`/ws/app`、`/ws/arm`、`/ws/dog` |
| **UDP 辅助发现** | `0.0.0.0:8766` | 响应 `SPARKBOT_DISCOVER` 返回 `ws_port: 8765` |

## 各模块快速开始

### 1. 地瓜主控 (`board/`)

```bash
cd board
uv sync
# 启动主控 Hub（默认启用相机、多车 WS、AI Bot 框架与游戏引擎）
uv run ocean-board
# 若在无 Gemini 335 相机的电脑上本地调试，可使用 mock 相机模式：
uv run ocean-board --camera mock
```

一键部署到 `192.168.1.221`：
```bash
cd board
uv run python scripts/deploy_to_rdk.py
```

### 2. 机械臂队友并发联调 (`arm_sdk/`)

机械臂队友拉取本仓库后，直接在 `arm_sdk/` 下开发，无需修改 `board/` 代码：

```bash
cd arm_sdk
uv sync
# 启动内置双臂 Mock（同时模拟 PiPER-X 和 A03 响应 RDK 指令）
uv run arm-mock --hub ws://192.168.1.221:8765/ws/arm
# 正式接入真实机械臂 SDK 时，编辑并运行：
uv run arm-worker --hub ws://192.168.1.221:8765/ws/arm
```

### 3. 生成车顶 2cm × 2cm 二维码/ArUco 标签

```bash
cd board
uv run python scripts/generate_markers.py --out output/markers
```

生成 A4 可直接按 100% 原比例打印的 PDF/PNG（含 `A1`–`A5` 车顶 2cm × 2cm 标签与场地四角标定码）。

### 4. 小车固件 (`firmware/`)

- 头部主控固件：[firmware/sparkbot_head](firmware/sparkbot_head)（基于 v2.0.0，默认内置 `OpenNet-2.4G` 与主控目标 `192.168.1.221:8765`）。
- 履带底盘固件：[firmware/tracked_chassis](firmware/tracked_chassis)。
- 5 台小车烧录**完全相同的固件**，通过芯片 MAC（在 `board/config/arena.yaml` 注册）或下发 `car_id` 映射为 `A1`–`A5`。

### 5. Android 遥控 App (`app/android/`)

使用 Android Studio 或 `./gradlew assembleDebug` 构建安装到 4 台 Android 设备，连接 `OpenNet-2.4G`，在设置/顶部选择各自认领的小车（`A1`–`A4`），即可通过 RDK Hub 实时控制对应小车并查看状态。
