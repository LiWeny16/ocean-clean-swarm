# AGENTS.md — 《蓝色循环》Ocean Clean Swarm 团队与 AI 协同开发指南

本仓库 (`https://github.com/LiWeny16/ocean-clean-swarm.git`) 为多成员、多设备实时联调工程。**所有人类开发者与 AI 编程助手在执行任何任务时，必须遵守以下 Git 协同规则与模块边界约定。**

---

## 1. 多人协作与 Git 同步铁律（必读）

因为有多名开发者（及各自的 AI Agent）同时在不同模块上推进，为防止代码冲突与进度不同步：

1. **每次任务开始前，必须先检查远程仓库最新代码**：
   - 收到新需求或准备修改代码前，**先执行**：
     ```bash
     git fetch origin
     git status -sb
     git log HEAD..origin/main --oneline
     ```
   - 如果远程 `origin/main` 已有新提交，**必须先同步合并**再动手开发：
     - 工作区干净时：`git pull --rebase origin main`
     - 工作区有未提交改动时：先明确本地改动归属，再 `git stash push -m "wip"` -> `git pull --rebase origin main` -> `git stash pop` 并解决冲突。
   - 若发现其他人刚修改了你即将编辑的同一文件，先通读对方最新提交，**保留队友改动，在其基础上增量实现**，禁止盲目覆盖。

2. **每个开发节点完成后，必须验证并同步推送到 GitHub**：
   - 做到**“一个可验证节点 = 一次原子提交 + 立即推送”**，不要长时间本地囤积大量未提交代码。
   - **节点提交前标准流程**：
     1. 运行所改模块的构建与自动化测试（见第 4 节）。
     2. 执行 `git fetch origin && git pull --rebase origin main` 再次确认同步最新远程代码；如发生 rebase 冲突，解决后**必须重新跑通测试**。
     3. 用 `git status` 检查变更范围，**只暂存本任务明确修改的源码与文档**（避免把未忽略的大型临时素材包/二进制/本地测试产物误提交）。
     4. 提交并推送至 `origin main`（除非团队另有临时特性分支约定）：
        ```bash
        git add <changed-files-or-dirs>
        git commit -m "<type>(<scope>): <concise summary>"
        git push origin main
        ```
   - **禁止**在共享分支 `main` 上执行 `git push --force` / `git reset --hard origin/main` 抹除他人或远程记录。

3. **跨端协议变更同步约定**：
   - 只要修改 WebSocket 消息格式、字段名或车辆/机械臂/机器狗状态枚举，必须同步更新：
     - [docs/protocols/ws-protocol.md](docs/protocols/ws-protocol.md)
     - 对应的发送端与接收端代码及单元测试。

---

## 2. 仓库目录与并发开发职责边界

推荐按目录分工并行开发，减少多人同文件编辑冲突：

| 目录 | 负责范围 | 运行环境 | 协同注意点 |
| --- | --- | --- | --- |
| `board/` | RDK S100 唯一主控（`GameEngine`、《蓝色循环》计分/惩罚规则、视觉 ArUco/垃圾识别、2D A* 避障、4 车调度、分类固定计分、Web 裁判大屏 `:8080`、WS Hub `:8765`） | 地瓜 RDK S100 (Ubuntu aarch64, Python 3.10 + `uv`) | 设备配置在 `board/config/arena.yaml`，地图与规则在 `board/config/maps/blue_cycle.json`，改规则务必补 `board/tests/` |
| `arm_sdk/` | 松灵 PiPER-X 投球与擎羽 A03 机械臂客户端（`/ws/arm`）及 Mock | 机械臂主机 / RDK | 通过 `/ws/arm` 对接，非必要不改 `board/` 内部引擎 |
| `dog_sdk/` | Vbot 机器狗语音播报、屏幕表情与动作桥接（`/ws/dog`） | Vbot 机载端 (ROS2 Humble) | 保持单实例运行 `vbot_worker.py` |
| `app/android/` | 「蓝色循环 · 地瓜号」Android Jetpack Compose 遥控 App（海港选船大厅 + 单船海洋小岛驾驶舱 + 震动反馈） | Android 手机 (`com.digua.sparkbotrc`) | 启动后连接 `/ws/app` 先选船再登船，严禁恢复“单机同时抢控全队”逻辑 |
| `firmware/` | 4 台小车统一固件：`sparkbot_head` (ESP32-S3) + `tracked_chassis` (ESP32-C2) | Windows ESP-IDF v6.0.2 | 纯本地控制（已移除云端绑定）；底盘保留 `w9` 红闪惩罚 / `w10` 白闪脱困灯效 |
| `docs/` & `README.md` | 系统架构图、WebSocket 协议、总览文档 | Markdown | 规则/端口/灯效变更时随节点同步更新 |

---

## 3. 全局硬件、网络与共享调试约束

- **网络段**：路由器 `OpenNet-2.4G`（网关 `192.168.1.1`），所有设备处于 `192.168.1.0/24`
- **RDK S100 主控**：`192.168.1.117`（WS Hub `:8765`，UDP 发现 `:8766`，Web 裁判大屏 `http://192.168.1.117:8080`）
  - 注意：`192.168.1.117` 是全队共享主控板；重新部署 (`deploy_to_rdk.py`) 或重启 `ocean-board` 进程前，先确认场上没有队友正在进行的联调，且重启 `ocean-board` 时先清理旧进程再后台拉起（避免命令行自杀）。
- **Vbot 机器狗**：`192.168.1.118`，`/ws/dog` 单实例运行。
- **ESP32 串口与烧录**（Windows）：若系统装有 `rk-serial` 协调工具，烧录前必须走 `handoff-start` 释放端口、完成 `idf.py -p COMx flash` 后执行 `handoff-finish`，禁止硬抢串口。

---

## 4. 各模块验证命令（推送前按改动范围执行）

- **主控端 `board/`**：
  ```bash
  cd board
  uv run pytest -v
  ```
- **Android 端 `app/android/`**：
  ```powershell
  cd app/android
  .\gradlew.bat testDebugUnitTest assembleDebug --no-daemon
  ```
- **ESP32 固件 `firmware/`**：
  - `firmware/tracked_chassis`：`idf.py build`
  - `firmware/sparkbot_head`：`idf.py build`（需保留 `CMakeLists.txt` 中对 `CMAKE_NINJA_FORCE_RESPONSE_FILE=1` 的 Windows 路径长度规避）
- **部署同步至 RDK S100**：
  ```bash
  uv run --project board --with paramiko python board/scripts/deploy_to_rdk.py
  ```
