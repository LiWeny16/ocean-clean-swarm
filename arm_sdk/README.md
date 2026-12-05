# 机械臂接入端 (`arm_sdk`)

本目录供负责 **松灵 PiPER-X 六轴机械臂** 与 **擎羽科技 A03 柔性机械臂** 的同学独立开发，通过 [WebSocket 核心协议](../docs/protocols/ws-protocol.md) 与主控 **RDK S100 (`192.168.1.221`)** 对接。

## 快速开始

```bash
cd arm_sdk
uv sync

# 1) 启动双臂 Mock（无真机时也能和主控完整联调）
uv run arm-mock --hub ws://192.168.1.221:8765/ws/arm

# 2) 接入真实机械臂控制逻辑后启动
uv run arm-worker --hub ws://192.168.1.221:8765/ws/arm
```

## 你只需关注一个文件

在 [src/arm_worker/client_template.py](src/arm_worker/client_template.py) 的 `DualArmHandler` 中实现：
- `handle_piper_x(action, params)`：接入松灵 PiPER-X SDK / ROS2 动作
- `handle_a03(action, params)`：接入擎羽 A03 柔性臂动作
- `on_estop(arm_id)`：急停安全回调

协议的断线重连、`arm_register`、`arm_ack`、`arm_state`、`arm_result` 回执已全部封装好，不需改动 `board/` 任何代码即可丝滑合流。
