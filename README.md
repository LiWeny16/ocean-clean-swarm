# 《蓝色循环》Ocean Clean Swarm

基于 **地瓜 RDK S100 唯一主控**、**Orbbec Gemini 335 顶部视觉**、**4 台 ESP32 SparkBot 履带小车（A1–A4）**、**Android 遥控端**、**松灵 PiPER-X 机械臂接入端**与 **Vbot 机器狗反馈端**的海洋垃圾分类竞技系统。

公开仓库：<https://github.com/LiWeny16/ocean-clean-swarm>。本仓库提供游戏规则、主控、App、小车固件、设备通信与离线测试所需源码。**PiPER-X 实机适配尚未完成，垃圾视觉使用演示色标；下文区分可复现的软件能力与仍需现场接入的硬件能力。**

## 游戏机制概览

- **地图**：180 × 90 cm；四岛图案与碰撞长宽各扩大 1 cm，现为 11.5 × 11.5、7 × 7、7 × 7、15 × 15 cm。机械臂底座 17 × 17 cm；画面中心 (90,45) cm 标有 10 × 10 mm 白色实心叉，笔画 1.5 mm；右侧实心白色走线孔标记半径 1 cm，圆心为印刷坐标 (104,45) cm，距底座右边缘 5.5 cm；横向椭圆漩涡 32 × 14 cm，中心 (50,45) cm；漩涡、白叉和白圆沿 Y=45 cm 对齐；浮标线距上下边各 5 cm。RDK 岛中心为印刷坐标 (123.5, 75) cm，下缘距下浮标线 2.5 cm，右缘距黄／红色区 3 cm；这两条缝均不能独立通车。
- **四台 8 × 8 cm 小车**：A1–A4，默认两名真人与两名 AI，统一分类和惩罚规则。无第五台洋流车；可选风扇事件未启用。
- **分类固定计分**：泡沫进 A 得 2 分、瓶盖进 B 得 4 分、鱼网进 C 得 6 分；右上 A 区为 40 × 34 cm；右下绿 A（40 × 12）、黄 B（40 × 10）、红 C（40 × 8 cm）为从上到下的三条横向长条，四块色区左右边缘统一对齐（X=134–174 cm），上下两组间距 4 cm，最上／最下色区到浮标图案可见边缘均为 2.3 cm（到连接线分别 3.25、4.75 cm），三条之间垂直间隔 2 cm，不再嵌套。错类 0 分并可继续推送。垃圾中心决定最终区域，静止且脱离接触连续 1.5 秒后归最后有效推送者，每个跟踪 ID 只结算一次，多车归属不明暂缓。
- **100 秒比赛、标准计划投放 9 件**：开局每类 2 件，40 秒时每类补 1 件，额外批次默认关闭。投放期间锁车、暂停计时，确认机械臂安全归位后继续；失败保持暂停。数量和时点为当前配置参数，实机投放依赖完成的硬件适配器。
- **危险区**：车身面积 30%（19.2 cm²）进入漩涡或越过任一浮标线，持续 0.2 秒触发停车红闪 3 秒；随后白闪、全速无敌 3 秒。无敌结束仍压线会再判，第三次触险本局出局。赛前练车也有罚停和无敌，警告不带入正式比赛。
- **AI 与排名**：两种收益策略结合 1 cm 网格 A*，选择匹配垃圾类型的有效回收区；无可行路径时停车。积分优先，再比较正确回收件数，均相同则并列。
- **显示与管理**：观众大屏展示地图、排名和回收成果。驾驶舱实时显示登船人数，首位登船的船长可单人或多人开赛，离船后按登船顺序递补；右上角菜单打开独立 `/admin` 面板，由 S100 服务端验证 PIN 后控制比赛。结束时锁住四台车。

唯一地图数据入口为 [board/config/maps/blue_cycle.json](board/config/maps/blue_cycle.json)，由 [arena.yaml](board/config/arena.yaml) 引用；[工程坐标、航道净宽与接入说明](docs/maps/blue-cycle/README.md) 随仓库公开。高清印刷原稿未纳入仓库，大屏预览不能替代 180 × 90 cm 印刷文件；软件复现可直接使用公开的地图配置与工程几何。

## 版本说明

- 环境与依赖说明的历史核对基线：[`91c35863073c12e720260c354dad8898a30298a7`](https://github.com/LiWeny16/ocean-clean-swarm/commit/91c35863073c12e720260c354dad8898a30298a7)。当时远程 `main` 指向此提交；后续地图及网络变更以当前 checkout 为准，**尚无正式比赛 Tag**。
- `ocean-board` 与 `arm-worker` 包版本均为 `0.1.0`；Android 为 `versionName=1.0.0`、`versionCode=1`；头部固件 `PROJECT_VER=2.0.0`；底盘未单独声明版本号。这些是各模块元数据，不是统一比赛版本号。
- 比赛提交前由团队验收并记录包含最终文档的完整 Commit ID，再决定是否创建比赛 Tag。以下命令获取当前 main 并记录实际 Commit；复现本次独立回收区布局时，请勿切回上述历史核对基线。后续比赛以团队公布的 Commit / Tag 为准。

```bash
git clone https://github.com/LiWeny16/ocean-clean-swarm.git
cd ocean-clean-swarm
git rev-parse HEAD  # 保存完整 Commit ID，后续可用 git switch --detach <Commit ID> 锁定
```

## 系统架构与仓库目录结构

S100 的 `board/src/ocean_board/main.py` 在同一主控进程中启动相机、视觉、游戏引擎、AI、WebSocket Hub 和 Web 页面；其余设备作为客户端接入，不各自裁决游戏。Android 的直连遥控模式是独立调试功能，比赛使用 Hub 模式。

**RDK X5 LE**：目前仅在部署信息中登记地址 `192.168.1.192`，未发现其独立服务入口、协议角色或已接入的推理任务。具体用途需团队确认；当前启动流程不依赖 X5 LE，它不替代 S100 主控。

```text
ocean-clean-swarm/
├── board/                  # RDK S100 唯一主控：视觉、游戏、AI、WS Hub、Web 大屏
├── arm_sdk/                # PiPER-X / A03 WebSocket 客户端骨架与 Mock
├── dog_sdk/                # Vbot 本机 ROS2 + WebSocket 语音、表情、动作桥接
├── app/android/            # Kotlin / Jetpack Compose Android 遥控端
├── firmware/               # sparkbot_head（ESP32-S3）与 tracked_chassis（ESP32-C2）
├── docs/                   # 系统架构、通信协议、ArUco 与地图工程说明
└── assets/                 # 机械结构件与 digua-face 表情源文件 / 构建工具
```

各模块通过 [WebSocket 协议](docs/protocols/ws-protocol.md) 协作。下表的 `/ws` 为现有小车固件实际使用路径，Hub 也接受 `/ws/car`。

## 硬件清单与连接方式

| 硬件 / 型号 | 作用 | 连接对象与方式 | 通信 / 当前接入边界 |
| --- | --- | --- | --- |
| 地瓜 RDK S100 | 唯一主控 | 接入比赛路由器；相机接 USB | Python 主控、TCP 8765、UDP 8766、HTTP 8080 |
| Orbbec Gemini 335 | 顶部 RGB 取图、ArUco 定位及色标检测 | USB 连接 S100，固定覆盖整张地图 | Orbbec SDK；可采深度，但当前游戏判定只使用 RGB |
| 4 × SparkBot 头部（ESP32-S3） | 接收遥控、上报状态、屏幕反馈 | 2.4 GHz Wi-Fi 连接路由器，主动连接 S100 | WebSocket JSON `/ws`；`telemetry` 注册，`set_car_id` 持久化车号 |
| 4 × 履带底盘（ESP32-C2） | 电机、灯效、电池状态 | 每台对应 S3，通过原有 4P 磁吸接口连接 | UART 115200、8N1；S3 TX GPIO38 → C2 RX GPIO18，C2 TX GPIO10 → S3 RX GPIO48；接口含 5V/GND，按原机接线 |
| Android 手机 | 真人玩家操控 | 与 S100 同一局域网 | `/ws/app`；默认 2 真人只需 2 部，4 真人模式需 4 部；Android 8.0 / API 26 及以上 |
| PiPER-X / 机械臂控制主机 | 抓取、放置及归位 | 控制主机经局域网连 S100；控制主机到机械臂的实际接口待适配 | `/ws/arm`、`arm_id=piper_x`；厂商 SDK、接线与控制器版本尚未纳入可运行实现 |
| 擎羽 A03（可选） | 预留第二机械臂 | 同一机械臂 Worker 可注册 `a03` | 当前处理器仅延时返回，不是实机驱动；核心垃圾生成只调用 PiPER-X |
| Vbot 机器狗 | 赛时背景音乐、常驻主持、规则问答、得分和终场解说 | Vbot 本机 Worker 经局域网连 S100 | `/ws/dog` 接收裁判事件，`/api/state` 提供比分与排名 |
| OpenWrt / 2.4 GHz 路由器 | 提供设备互通网络 | 连接 S100、小车、手机及设备主机 | IP 网络与 UDP 发现；关闭客户端隔离或配置允许所需端口 |
| RDK X5 LE（可选） | 暂仅登记现场网络节点 | 同一局域网 | 当前无代码职责；不在核心依赖链中 |

机械臂运动包络、线缆和人员作业区需现场确认，不能只按地图上的 17 × 17 cm 底座推断安全范围。

## 开发环境与网络配置

### 依赖与版本依据

| 模块 | 环境与关键版本 | 仓库依据 / 未锁定项 |
| --- | --- | --- |
| S100 主控 | 仓库部署约定 Ubuntu 22.04 aarch64、Python 3.10；项目允许 `>=3.10,<3.13`，`.python-version` 为 `3.10` | [board/pyproject.toml](board/pyproject.toml)、[board/uv.lock](board/uv.lock)；现场 RDK OS 镜像和 Python 补丁版本需确认 |
| Python / uv | `uv sync --locked`；锁定 NumPy 2.2.6、OpenCV contrib 4.11.0.86、Pydantic 2.14.4、PyYAML 6.0.4、websockets 17.4 | uv 工具本身未固定版本；dev 为 pytest 9.2.0、pytest-asyncio 1.5.0；可选部署依赖 Paramiko 5.1.0 |
| Orbbec | `orbbec` extra：Python 3.10/3.11 锁定 `pyorbbecsdk2==2.0.18`，Python 3.12 分支为 2.1.3 | 代码优先导入 `pyorbbecsdk`，再尝试 `pyorbbecsdk2`；USB 访问权限、设备固件与可用流格式需现场验证 |
| 机械臂 Worker | Python `>=3.10,<3.13`，默认 3.10；websockets 17.4 | [arm_sdk/pyproject.toml](arm_sdk/pyproject.toml)、[arm_sdk/uv.lock](arm_sdk/uv.lock)；未声明 PiPER-X / A03 厂商 SDK 及版本 |
| Android | Gradle Wrapper 8.9、AGP 8.5.2、Kotlin 2.0.21、Compose BOM 2024.09.03；Java/Kotlin 编译目标 17；compile/target SDK 34、min SDK 26 | [构建脚本](app/android/app/build.gradle.kts)、[插件版本](app/android/build.gradle.kts)、[Wrapper](app/android/gradle/wrapper/gradle-wrapper.properties)；本地构建使用 JBR 21，Android Studio 版本未记录，CLI 构建不依赖 IDE |
| ESP32 固件 | 仓库协作约定 ESP-IDF 6.0.2；头部 `esp32s3` / `ESP_SPARKBOT`，底盘 `esp32c2` | [AGENTS.md](AGENTS.md)、[头部组件依赖](firmware/sparkbot_head/main/idf_component.yml)、[底盘依赖](firmware/tracked_chassis/components/light_control/idf_component.yml)；头部清单要求 IDF `>=5.4.0`，底盘有 IDF 6.x 兼容处理；组件 `dependencies.lock` 未入库，完整传递依赖尚未冻结 |
| Vbot | 系统 Python3、厂商 ROS2 Humble；`rclpy`、`geometry_msgs`、`function_msgs`、`lowlevel_msg`、`peripheral_msgs`、`software_msgs`、`speech_msgs`、`websockets` | [run_vbot.sh](dog_sdk/run_vbot.sh)、[vbot_worker.py](dog_sdk/vbot_worker.py)；厂商消息包、系统镜像及狗端 websockets 版本未锁定，不能在普通 PC 上仅 pip 安装后替代 |

ESP-IDF 的 Python、CMake、Ninja 和交叉编译器使用其工具链环境；不要混用 `board/.venv`。首次安装依赖、Android SDK 和 IDF 组件需要访问相应软件源。固件目录保留了上游参考文档，其中部分图片 / CAD 路径不在本仓库，不能视为完整机械制造资料。

Android 与头部固件直接使用已提交的表情生成物，常规编译不需要 Node.js。仅重新生成表情时需 Node.js 18 及以上和 npm，工具具体版本未单独锁定；[表情构建目录](assets/digua-face/README.md) 的依赖锁定为 Motion 15.0.1、esbuild 0.28.2。

### 局域网与凭据

以下内网 IP 仅为比赛现场示例，可按实际 LAN 修改；SSH 用户名为 `<RDK_SSH_USER>` / `<VBOT_SSH_USER>`，密码为 `<SSH_PASSWORD>`，Wi-Fi 密码为 `<WIFI_PASSWORD>`，不要将实际值提交到仓库。

| 配置项 | 示例 / 默认值 | 修改位置 |
| --- | --- | --- |
| S100 / 网关 | `192.168.1.117` / `192.168.1.1` | 主控实际网卡地址由操作系统配置；`board/config/arena.local.yaml` 中的 `network` 仅记录地址与设置服务监听 |
| Wi-Fi | SSID `OpenNet-2.4G`，2.4 GHz | 路由器与设备配网；YAML 中 `wifi_ssid` 不会替硬件连接 Wi-Fi |
| X5 LE / Vbot | `192.168.1.192` / `192.168.1.116` | OS / DHCP 地址；Vbot Worker 的 `--hub` 指向 S100 |
| 车辆 / App / 机械臂 / Vbot | TCP `8765` | `network.ws_port`；分别为 `/ws`（兼容 `/ws/car`）、`/ws/app`、`/ws/arm`、`/ws/dog`；手机设置、固件 NVS `server_host/server_port` 和 Worker `--hub` 要一致 |
| 自动发现 | UDP `8766` | `network.udp_discover_port`；小车广播 `SPARKBOT_DISCOVER`，固件默认发现端口也为 8766 |
| 观众 / 管理页 | HTTP `8080`，`/` / `/admin` | `network.web_port`；当前 Android 管理页链接固定 8080，改 Web 端口后需手工用浏览器打开正确 URL |
| 管理员 PIN | 环境变量 `OCEAN_ADMIN_PIN` | 在 S100 启动进程前设置；未设置则拒绝管理登录，普通观众页仍可访问 |

`.gitignore` 已忽略 `*.local.yaml` 与 `.env`。**程序不会自动加载 `.env`**；以下使用交互输入并导出 PIN。HTTP / WebSocket 未启用 TLS，车端、机械臂与机器狗注册未实现设备鉴权，应在受控比赛局域网运行，不直接暴露到公网。

**公开源码仍有凭据残留待处理**：Android `SettingsRepository.kt`、头部固件 `application.cc` / `wifi_board.cc` 含默认 Wi-Fi 凭据，两个 `deploy_to_*.py` 脚本含默认 SSH 密码，且已进入 Git 历史。本文不再展示这些值，也不把现有一键部署脚本作为默认复现步骤。团队应先轮换实际凭据，再清理硬编码；仅修改 README 无法消除历史泄露。不要未经协同重写历史或强制推送。

## 各模块快速开始

以下命令均为 **Bash**，除特别注明外从仓库根目录执行；需要在不同设备或终端启动的进程分别运行。Windows 团队使用已初始化的 ESP-IDF / Gradle 环境执行对应命令，不把 Bash 的环境激活语法直接粘贴到 PowerShell。

### 1. Python 环境与配置

先准备 Python 3.10 与 pip；uv 未安装时安装用户级工具，然后使用锁文件安装主控开发依赖：

```bash
python3 -m pip install --user uv
export PATH="$HOME/.local/bin:$PATH"
uv --version
uv sync --project board --locked --extra dev
uv sync --project arm_sdk --locked
cp -n board/config/arena.yaml board/config/arena.local.yaml
```

编辑 `board/config/arena.local.yaml` 的网络、车辆 MAC 和机械臂标定参数。副本保持在同一 `config/` 目录，确保相对 `map_file: maps/blue_cycle.json` 能正确解析。不要覆盖唯一地图中的已确认游戏规则。

### 2. Gemini 335 与场地标定

在 S100 上接好相机并安装 Orbbec 可选依赖。

```bash
uv sync --project board --locked --extra dev --extra orbbec
```

普通打印机使用 [A1–A5 A4 打印稿](assets/markers/2d/A1-A5-A4.pdf)。选 100% 实际大小，测量黑色编码区为 20 × 20 mm，保留白边。每车对应的 PNG 和 3D 双色码片见 [定位资产](assets/markers/README.md)。

车顶标签采用 `DICT_4X4_50`，A1–A5 分别是 ID 1–5，标签上边朝车头。比赛配置使用 A1–A4，A5 为备用。场地标定码 10、11、12、13 的中心分别对应 180 × 90 cm 比赛区域的左下、右下、右上、左上角。

印刷坐标从左上角起算，单位为厘米。主控坐标从左下角起算，单位为米（`x=x_cm/100`，`y=(90-y_cm)/100`）。四角同时可见时主控求出桌面映射。标定过期或图像尺寸变化时，主控暂停发布定位，直到重新读齐四角。详见 [标签约定](docs/protocols/markers.md)。


### 3. 小车固件、配网与注册

四台车各烧录相同的 S3 头部固件和 C2 底盘固件，通过车号 / MAC 区分。先在已初始化的 **ESP-IDF 6.0.2** 环境中检查工具链，再分别编译；头部默认选择 `ESP_SPARKBOT`、16 MB Flash 与 Octal PSRAM，需与实际板型匹配。

```bash
idf.py --version
(cd firmware/sparkbot_head && idf.py set-target esp32s3 && idf.py build)
(cd firmware/tracked_chassis && idf.py set-target esp32c2 && idf.py build)
```

分别接入待烧录设备，输入系统识别的串口（例如 `/dev/ttyUSB0` 或 `COM3`），核对目标芯片后烧录；退出 monitor 使用 Ctrl+]。共享串口若有 `rk-serial` 管理，应按团队约定先交接。

```bash
read -r -p "ESP32-S3 烧录串口：" S3_PORT
(cd firmware/sparkbot_head && idf.py -p "$S3_PORT" flash monitor)
read -r -p "ESP32-C2 烧录串口：" C2_PORT
(cd firmware/tracked_chassis && idf.py -p "$C2_PORT" flash monitor)
```

配网使用小车的 Wi-Fi 配置模式 / `Xiaozhi-xxxx` 热点与 Android 配网页（门户 `192.168.4.1`）。目标是当前局域网与 S100 地址；固件支持 `set_wifi` 写入 NVS 的 `server_host`、`server_port`、`car_id`，协议见 [set_wifi / set_car_id](docs/protocols/ws-protocol.md)。当前 Hub 玩家通道没有转发 `set_wifi`，不要将“通过主控远程配网”视为已完成能力；如需修改已存地址或车号，需使用固件配置 / 独立直连调试入口。

启动 S100 后逐台上电检查注册：Hub 校验上报 `car_id` 与配置 / 已学习 MAC 是否一致，拒绝冲突身份或不同 MAC 抢占在线车位；空车号先按 MAC 匹配，否则从未配置 MAC 的空闲槽分配并下发持久化 `set_car_id`。首次接入应逐台确认 A1–A4、MAC 与车顶标签一致，并在本地 YAML 固定 MAC；已有错误 NVS 车号需先修正，修改 YAML MAC 不会自动重写冲突车号。车辆重连先发送停车指令；遥测超时默认 5 秒、单次发送超时 0.35 秒，可在本地 `network` 配置调整。

### 4. S100 主控启动

实机显式指定 `--camera orbbec`，相机不可用时直接报错。默认 `auto` 会按 Orbbec → OpenCV UVC → Mock 降级，不能只凭进程启动成功认定接入了真相机。

```bash
read -r -s -p "设置本机管理员 PIN：" OCEAN_ADMIN_PIN
printf '\n'
export OCEAN_ADMIN_PIN
uv run --project board --locked --extra dev --extra orbbec ocean-board --config board/config/arena.local.yaml --camera orbbec
```

主控保持运行；另开终端或浏览器访问 `http://192.168.1.117:8080/` 与 `/admin`。仅启动服务不会自动开赛。现有 `board/scripts/deploy_to_rdk.py` 只上传文件、安装依赖，不负责启动服务；还存在默认密码和主机密钥检查问题，需先完成独立安全整改。

仓库也提供 [systemd 开机服务](board/systemd/ocean-board.service)，安装方法见 [主控模块说明](board/README.md)。模板使用 `/opt/ocean-clean-swarm/board`、`config/arena.yaml` 和配置默认的 `auto` 相机，并从 `/etc/default/ocean-board` 读取可选环境变量。实机使用前需核对部署路径，将 `ExecStart` 调整为本地配置与显式 `--camera orbbec`，在仅 root 可读的本机环境文件设置 PIN。设备若已启用该服务，不要再同时运行上述前台进程；通过服务管理运行实例，避免端口冲突。

### 5. PiPER-X / A03 接入

无真机械臂时，可在另一终端验证注册和任务回执：

```bash
uv run --project arm_sdk --locked arm-mock --hub ws://192.168.1.117:8765/ws/arm
```

Mock 只等待并返回成功，**不会移动实体机械臂，也不会改变相机画面中的垃圾**。真实接入前必须在 [DualArmHandler](arm_sdk/src/arm_worker/client_template.py) 实现 `handle_piper_x` 的抓放与 `home`、`on_estop` 的硬件停车，并提供厂商 SDK / 接线说明；当前 PiPER-X 方法会抛出 `NotImplementedError`，A03 方法只是延时占位。适配完成后才使用：

```bash
uv run --project arm_sdk --locked arm-worker --hub ws://192.168.1.117:8765/ws/arm
```

在本地 YAML 填写 `arms.safe_drop_points` 和 `arms.swept_rect`（左下角原点、米），现场确认每个安全落点与运动包络。`endpoints` 当前用来定义机械臂槽位，真实连接由 Worker 主动建立，不是 S100 根据空字符串自动连接硬件。默认落点为空、包络为 null，会阻止自动投放 / 开局。

### 6. Vbot 接入（可选反馈设备）

Vbot 需已有厂商 ROS2 Humble 环境和上述消息包，且系统 Python 能导入 `websockets`；仓库未提供完整系统镜像或厂商 SDK 安装包。使用已验证的 SSH 用户与密钥 / 交互密码复制文件，不使用脚本内置凭据：

```bash
read -r -p "Vbot SSH 用户名：" VBOT_SSH_USER
ssh "${VBOT_SSH_USER}@192.168.1.116" 'mkdir -p /userdata/vbot'
scp -r dog_sdk "${VBOT_SSH_USER}@192.168.1.116:/userdata/vbot/"
```

上述 SSH 账号需有该目录的写权限。然后在 **Vbot 本机终端**运行以下命令。启动脚本固定设置 `RMW_IMPLEMENTATION=rmw_fastrtps_cpp`、`ROS_DOMAIN_ID=178`、`ROS_LOCALHOST_ONLY=1`；S100 通过 WebSocket 通信，无需加入狗端 ROS2 域。保持单个 Worker 实例。

```bash
source /opt/vita/ros/humble/setup.bash
source /opt/vita/aorta/ros/local_setup.bash
/usr/bin/python3 -c 'import rclpy, websockets, function_msgs, geometry_msgs, lowlevel_msg, peripheral_msgs, software_msgs, speech_msgs; print("Vbot imports OK; websockets", websockets.__version__)'
cd /userdata/vbot/dog_sdk
bash run_vbot.sh --hub ws://192.168.1.117:8765/ws/dog
```

Worker 调用 `/set_speak`、`/volume_control`、`/display_node/play_emotion`、`/light_node/control`、`/head_action`，并使用 `/locomotion/status` 与 `/vel_cmd`。底盘庆祝动作只在允许运动且收到 `RL_TROT` 状态时发出；初次联调可在主控本地 YAML 设置 `dog.allow_locomotion: false`。连接或 `dog_ack` 不代表这些服务已经完成动作，须现场核验。

### 7. Android 构建、安装与连接

准备可运行 AGP 8.5.2 的 JDK、Android SDK Platform 34 / Build Tools / Platform Tools，设置 `JAVA_HOME` 与 `ANDROID_HOME`（或使用 Android Studio 生成的 `app/android/local.properties`）。不要提交本机 SDK 路径；使用仓库 Wrapper，不要求安装系统 Gradle。

```bash
java -version
(cd app/android && bash ./gradlew testDebugUnitTest assembleDebug --no-daemon)
adb devices
adb install -r app/android/app/build/outputs/apk/debug/app-debug.apk
```

APK 的包名为 `com.digua.sparkbotrc`。手机与 S100 同网，在“连接设置”可一键连接现场 S100（`192.168.1.117:8765`），也可输入自定义主控地址；在选船页认领可用真人车后进入驾驶舱。AI 车不能作为真人车绑定；默认 A1/A2 为真人，A3/A4 为 AI。比赛运行且小车解锁后才能移动，松开摇杆、退后台或断连会触发停车。菜单中的管理员入口打开浏览器 `/admin` 并重新验证服务端 PIN。

### 8. 没有完整硬件时的核心复现

在有 Python 3.10 的开发机上执行主控测试，无需相机、小车或机械臂；测试会打开本机 WS / UDP / HTTP 端口，应避免端口占用：

```bash
uv run --project board --locked --extra dev pytest board/tests -q
```

测试覆盖地图转换、分类计分、归属与静止窗口、危险区面积、惩罚恢复、AI 路径 / 转向、投放中断，以及模拟车辆 / 机械臂 / 机器狗的 Hub 通信、车辆重连 / 超时与并发认领。该基线已有 76 项主控测试通过记录，Android JVM 测试 18 项通过、Debug 构建成功；这些不等同于实机闭环验收。

只想查看模拟视觉、大屏与管理状态时，创建单独的离线配置，显式绕过实物投放步骤；它不会改变正式配置或游戏规则：

```bash
uv run --project board --locked --extra dev python - <<'PY'
from pathlib import Path
import yaml
source = Path('board/config/arena.yaml')
config = yaml.safe_load(source.read_text())
config['camera']['backend'] = 'mock'
config['game']['manual_trash_setup'] = True
config['dog']['allow_locomotion'] = False
Path('board/config/arena.mock.local.yaml').write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False))
PY
read -r -s -p "设置离线演示管理员 PIN：" OCEAN_ADMIN_PIN
printf '\n'
export OCEAN_ADMIN_PIN
uv run --project board --locked --extra dev ocean-board --config board/config/arena.mock.local.yaml --camera mock
```

访问 `http://127.0.0.1:8080/` 和 `/admin`，输入本终端的 PIN 后开始比赛。此模式可观察生成的 ArUco / 色标、计时和状态切换，**小车连接状态仍为离线**；Mock 相机按固定动画生成车辆位置，不接收运动指令，无法据此验证真实推送、自动得分或机械臂补投。计分边界与通信闭环用上面的自动化测试复现。真机人工摆放调试也可使用 `manual_trash_setup`，但软件不会实际补充 9 件垃圾，必须由操作者处理；不要把该选项留在自动投放比赛配置中。

## 完整系统启动与复现流程

| 顺序 | 操作 | 通过条件 |
| --- | --- | --- |
| 1 | 克隆公开仓库，记录 / 检出上述 Commit | 能匿名获取核心源码；核对 `git rev-parse HEAD` |
| 2 | 按版本表准备 Python / uv、Android、ESP-IDF；安装锁定依赖 | Python 测试能运行；各 SDK 环境已确认 |
| 3 | 配置路由器、S100 IP、本地 YAML 与各客户端目标地址 | 同网段互通，8765/TCP、8766/UDP、8080/TCP 可达；不使用公开默认凭据 |
| 4 | 接好 Gemini 335，固定地图，打印并贴好车辆码与四角码 | 几何尺寸与 ID / 方向正确；标定在第 6 步进程启动后完成 |
| 5 | 编译、烧录两套固件，逐台配网并登记 MAC | A1–A4 与实车 / 标签一一对应；第 6 步检查 Hub 注册结果 |
| 6 | 在 S100 设置 PIN，显式用 `--camera orbbec` 启动主控 | 日志确认真相机；四角单应性与大屏位置 / 朝向人工核验通过；车辆在线 |
| 7 | 接入已完成适配的 PiPER-X Worker；按需启动 Vbot | 机械臂注册、落点 / 包络校准、实体抓放 / 归位 / 急停分别通过；Vbot 的 ROS2 服务可用 |
| 8 | 构建并安装 Android App，选择 Hub 模式与真人车 | 不重复认领；车辆在线；暂停时摇杆不可用 |
| 9 | 浏览器 `/admin` 验证 PIN，复位、选择 2 真人 + 2 AI 模式并开始 | 四车在港口等候，人员离开臂区；开局投放与归位成功才解锁并开始计时 |
| 10 | 检查分类得分、惩罚、断连停车与结束锁车 | 泡沫 A=2 / 瓶盖 B=4 / 鱼网 C=6；错类不结算；红闪罚停 3 秒后白闪无敌 3 秒，第三次出局；结束停止全部车辆 |

现场检查设备状态可在另一终端执行，远程查看时将地址改为 S100 的实际 IP：

```bash
curl --fail --silent --show-error http://127.0.0.1:8080/api/state
```

检查 `cars` 的在线 / 可见状态、`arms.piper_x`、`dog`、`last_error` 和 `match_state`。管理员可开始、暂停、继续、结束、复位、设置时长 / 角色、控制补投和全局急停；角色与时长只能在比赛外修改。补投过程中即使已暂停，再次暂停 / 急停也会使剩余批次失效，确认硬件待机后需复位再开始。共享 S100 部署 / 重启前须按 [协作约定](AGENTS.md) 确认现场无其他联调。

## 已知限制

- **已提供可连接真实设备的代码**：Orbbec / UVC 取流、S3 与 C2 控制和回报、Android Hub 遥控、Vbot ROS2 调用；本 README 不据此宣称现场全部实测通过。复现真实比赛还需要对应硬件、厂商系统环境、标定及安全检查。
- **视觉仍为原型**：垃圾使用 HSV 演示色标与近邻关联，不是材质分类模型；蓝色地图、遮挡、反光和同类交叉可能影响检测及 ID，重复得分防护仅对保持身份的跟踪 ID 有效。当前无四角标定强制门禁，无深度避障或人员检测。
- **机械臂尚未闭环**：PiPER-X 厂商 SDK、运动 / 抓取 / 硬件急停实现缺失；A03 为占位。默认配置因此不能完成自动投放开局；Mock 或人工摆放只能验证部分流程。
- **规划与惩罚边界**：A* 基于静态地图、车身保守包络和当前可见车辆，未验证真实多车碰撞、摩擦、推送形变或机械臂动态占位；恢复速度通过控制指令缩放限制，未标定真实物理速度是否恰为 50%。
- **Vbot 状态有待完善**：当前 Worker 未周期上报 `dog_state`，主控按最后业务消息 15 秒判断在线，空闲时可能显示离线；`dog_ack` 是收件回执，不是动作完成回执。
- **复现资料与安全待收尾**：RDK OS 镜像、X5 LE 实际职责、厂商 SDK / 固件版本、IDF 完整组件锁、高清印刷原稿及部分 CAD 资料需团队补充。公开代码和历史中的凭据需轮换并另行整改。
