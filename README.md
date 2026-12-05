# 《蓝色循环》Ocean Clean Swarm (多车协同海洋清理竞赛系统)

基于 **地瓜 RDK S100 (`192.168.1.221`)** 唯一主控、**Orbbec Gemini 335** 顶部视觉定位、**4 台 ESP32 Tank Spark 小车 (`A1`–`A4`)**、**Android 遥控端**、**Vbot 机器狗 (`192.168.1.116`)** 以及 **松灵 PiPER-X 投球机械臂** 的完整竞赛系统。

## 游戏机制概览（Moonfall v2）

- **地图**：180 × 90 cm；四岛图案与碰撞长宽各扩大 1 cm，现为 11.5 × 11.5、7 × 7、7 × 7、15 × 15 cm。机械臂底座 17 × 17 cm；漩涡 32 × 14 cm；浮标线距上下边各 5 cm。
- **四台 8 × 8 cm 小车**：A1–A4，默认两名真人与两名 AI，统一速度和惩罚规则。无第五台洋流车；可选风扇事件未启用。
- **分类固定计分**：泡沫进 A 得 2 分、瓶盖进 B 得 4 分、鱼网进 C 得 6 分；嵌套区域有效范围互斥，错类 0 分并可继续推送。垃圾中心决定最终区域，静止且脱离接触连续 1.5 秒后归最后有效推送者，每件只结算一次，多车归属不明暂缓。
- **100 秒比赛、标准 9 件垃圾**：开局每类 2 件，40 秒每类补 1 件，额外批次默认关闭。投放期间锁车、暂停计时，确认机械臂安全归位后继续。批次表缺失部分为首版可调参数。
- **危险区**：车身面积 30%（19.2 cm²）进入漩涡或越过任一浮标线，持续 0.2 秒触发停车红闪 3 秒；恢复时白闪、半速、禁计分，整车离开危险区域 0.5 秒后正常。
- **排名**：积分优先，再比较正确回收件数，均相同则并列。
- **显示与管理**：观众大屏展示地图、排名和环保成果。手机玩家页只显示自身状态与操控；管理员从独立 `/admin` 面板验证 PIN 后控制比赛与设备。

地图数据入口：[board/config/maps/blue_cycle.json](board/config/maps/blue_cycle.json)。[工程坐标、航道净宽与实机接入说明](docs/maps/blue-cycle/README.md)。

## 仓库目录结构

```text
ocean-clean-swarm/
├── board/                  # 【唯一主控端】地瓜 RDK S100 (192.168.1.221) Python (uv) 工程
├── arm_sdk/                # 【机械臂队友开发】独立 Python (uv) WebSocket 客户端/服务端骨架与 Mock
├── dog_sdk/                # 【机器狗反馈端】Vbot (192.168.1.116) ROS2 + WebSocket 语音/表情/动作桥接
├── app/                    # 【App 上位机】Android Kotlin Jetpack Compose 遥控端 (绑定 A1~A4)
├── firmware/               # 【ESP32 固件】4 台小车纯本地化统一固件 (sparkbot_head + tracked_chassis)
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
| **RDK X5 LE 开发板** | `192.168.1.192` | 接入 `OpenNet-2.4G`，由 OpenWrt 保留 DHCP 地址。登录用 `ssh root@192.168.1.192` |
| **Vbot 机器狗** | `192.168.1.116` (`vbot` / `vbot`) | 固定 IP，通过 `/ws/dog` 播报游戏情绪语音与动作 |
| **核心 WS Hub** | `ws://192.168.1.221:8765` | 统一承载 `/ws/car`、`/ws/app`、`/ws/arm`、`/ws/dog` |
| **UDP 辅助发现** | `0.0.0.0:8766` | 响应 `SPARKBOT_DISCOVER` 返回 `ws_port: 8765` |

## 各模块快速开始

### 1. 地瓜主控 (`board/`)

```bash
cd board
uv sync --extra dev
# 另在服务环境设置 OCEAN_ADMIN_PIN；未设置时管理命令将被拒绝。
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

生成 A4 可直接按 100% 原比例打印的 PDF/PNG（含 `A1`–`A4` 车顶 2cm × 2cm 标签与场地四角标定码）。

### 4. 小车固件 (`firmware/`)

- 头部主控固件：[firmware/sparkbot_head](firmware/sparkbot_head)（基于 v2.0.0，默认内置 `OpenNet-2.4G` 与主控目标 `192.168.1.221:8765`）。
- 履带底盘固件：[firmware/tracked_chassis](firmware/tracked_chassis)。
- 4 台小车烧录**完全相同的固件**，通过芯片 MAC（在 `board/config/arena.yaml` 注册）或下发 `car_id` 映射为 `A1`–`A4`。

### 5. Android 遥控 App (`app/android/`)

使用 Android Studio 或 `./gradlew assembleDebug` 构建安装到 4 台 Android 设备，连接 `OpenNet-2.4G`，在设置/顶部选择各自认领的小车（`A1`–`A4`），即可通过 RDK Hub 实时控制对应小车并查看状态。
