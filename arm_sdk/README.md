# 机械臂接入端 (`arm_sdk`)

本目录供负责 **松灵 PiPER-X 六轴机械臂** 与 **擎羽科技 A03 柔性机械臂** 的同学独立开发，通过 [WebSocket 核心协议](../docs/protocols/ws-protocol.md) 与主控 **RDK S100 (`192.168.1.117`)** 对接。

## 快速开始

```bash
cd arm_sdk
uv sync

# 1) 启动双臂 Mock（无真机时也能和主控完整联调）
uv run arm-mock --hub ws://192.168.1.117:8765/ws/arm

# 2) 接入真实机械臂控制逻辑后启动
uv run arm-worker --hub ws://192.168.1.117:8765/ws/arm
```

## 你只需关注一个文件

在 [src/arm_worker/client_template.py](src/arm_worker/client_template.py) 的 `DualArmHandler` 中实现：
- `handle_piper_x(action, params)`：接入松灵 PiPER-X SDK / ROS2 动作
- `handle_a03(action, params)`：接入擎羽 A03 柔性臂动作
- `on_estop(arm_id)`：急停安全回调

协议的断线重连、`arm_register`、`arm_ack`、`arm_state`、`arm_result` 回执已全部封装好，不需改动 `board/` 任何代码即可丝滑合流。
# X5 上的 A03 比赛动作

X5 继续使用队友现场验证过的擎羽遥操站（本机 8096），由它独占串口。主控通过 `/ws/arm` 发布比赛阶段。赛前缓慢举直并保持，开赛后末段在左右两个 8° 弯姿间交替，暂停或通信中断会停止。复位和结算后回到高举。动作沿用遥操站的限速。请在遥操站确认实机反馈和空夹爪并使能。

在 X5 的 `arm_sdk` 下执行一次 `uv run arm-a03-show --install-poses /opt/moonfall/a03/poses.json` 加入三个具名姿态，随后用 `uv run arm-a03-show` 接入 S100。既有遥操站及厂商 ROS 包由 X5 提供。开发参考队友的 [A03 交接](https://github.com/LiWeny16/ocean-clean-swarm/pull/1)。
