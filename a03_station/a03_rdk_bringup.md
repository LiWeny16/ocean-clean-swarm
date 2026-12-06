# 擎羽 A03 柔性机械臂 × RDK 接入与抓取方案 v0（2026-12-05 晚）

> 依据：厂商《擎羽科技 FEAGINE A03 产品用户手册 V1.1》（飞书，吕博 12-05 转发）
> https://feagine-robotics.feishu.cn/docx/ZxmRdFV9rodNB0x5D5Ecpw6Enge
> 以及 `ddc-hackathon docs read hardware` 里的 A03 条目。下面标「未实测」的都要在真机上核对。

## 1. 放哪：RDK（地瓜算力派）

- 厂商提供 ROS 2 Humble **ARM64** SDK 客户端（`qingyu_api_sdk_a02_a03_ros2-arm64_client.zip`，44 MB），对上 RDK（Ubuntu 22.04 aarch64）。
- SDK 只有 Linux 版（ROS1 Noetic amd64 / ROS2 Humble amd64+arm64）；MacBook 只能跑图形界面 `eduGUI-macos-arm64`，用来手动点动、找姿态。
- 评分「技术突破与集成」看 RDK 是否是真大脑；控制负载只是 USB 串口 100 Hz，RDK 足够。
- 风险（未实测）：RDK 系统自带 TROS（基于 Humble），SDK 的 deb 可能要求 `/opt/ros/humble` 的 ROS 2 包；手册 FAQ 有「安装 DEB 时缺少 ROS 插件」一条，缺什么装什么。

## 2. 接线

| 项 | 规格 |
|---|---|
| 供电 | 12 V，DC 5.5×2.1，接臂上 |
| 通信 | 臂上 Type-C → RDK USB，设备一般是 `/dev/ttyACM0` |
| 串口 | 115200；帧 `FF FE` + 模式(`01` 正解 / `10` 逆解) + 长度(`0E`) + 数据 + 校验(模式+长度+数据字节和 & 0xFF) + `FC` |

## 3. RDK 上的启动步骤（手册原命令）

```bash
mkdir -p ~/qingyu_sdk_client && unzip qingyu_api_sdk_a02_a03_ros2-arm64_client.zip -d ~/qingyu_sdk_client
cd ~/qingyu_sdk_client/qingyu_api_sdk_a02_a03_ros2-arm64_client
chmod +x check_update.sh current/env.sh current/run_bringup.sh
echo "$ROS_DISTRO"; uname -m              # 要 humble + aarch64
source /opt/ros/humble/setup.bash          # RDK 上若只有 TROS：source /opt/tros/humble/setup.bash（未实测）
source ./current/env.sh                    # 每个新终端都要 source
sudo apt install ./current/debs/<A03 runtime>.deb   # 只装 A03 的那个
sudo chmod 777 /dev/ttyACM0
qingyu_api_a03_control serial_device:=/dev/ttyACM0  # 或 ./current/run_bringup.sh serial_device:=/dev/ttyACM0
```

旋转夹爪版用 `qingyu_api_sdk_a03_rotating_gripper_ros2-arm64_client.zip`（10 MB）。

## 4. 接口

| Topic | 模式 | 字段 |
|---|---|---|
| `/qingyu_api` | `cmd_mode: 1` 正运动学 | `theta1` 0–60°，`theta2/theta3` 0–135°，`phi1..3` ±180°，`enable` |
| `/qingyu_api_pose` | `cmd_mode: 16` 逆运动学 | `x/y` ±0.47 m（另一版 ±0.53），`z` 0–0.7275 m（另一版 0–0.7875），`roll/pitch/yaw` ±180°，`enable` |

- 消息类型 `qingyu_api/msg/QingyuCommand`；`enable` = **夹爪开闭**（true 是合还是开，未实测）。
- 原点在底座底部中心；零点 = 臂竖直、各段同轴。
- **必须 100 Hz 持续发**；发 ROS 指令前关掉 GUI 控制（两边不能同时写）。
- 状态反馈话题名手册没写，启动后 `ros2 topic list` 看（第三方资料说是末端位姿 + IMU，100 Hz，无时间戳）。

## 5. 手册写死的边界（决定玩法设计）

- 末端定位精度 **15 mm**：不能靠精确定位。垃圾块比夹爪开口小一圈、投放口做漏斗、抓取点留 ±15 mm 余量。
- 负载：标称 600 g，**建议 200 g 以下**；弯得越大、越快，能力越差。
- 手册适合任务第一条就是「桌面拾取与放置」，并建议「视觉闭环 + 夹具引导」提精度。

## 6. 抓取方案（不做手眼标定）

1. **四点触碰标定**：用末端模式把夹爪尖依次移到桌面 4 个标记点（顶置相机也能看到的二维码中心），记下臂坐标 → 拟合 桌面坐标 → 臂坐标 的 2D 仿射。
2. **顶置相机定位**：二维码/颜色识别 → 桌面坐标 → 臂坐标。物体都在桌面，高度已知，单目足够。
3. **固定动作模板**（`src/a03/a03_pick.py`）：home → 目标正上方 `z_safe` → 慢降到 `z_grasp` → 夹 → 抬 → 投放口上方 → 开 → home。100 Hz 平滑插值、限速、限工作空间。
4. **可选精修**：腕部单目（DV89）把目标对到画面中心再下降（2D 视觉伺服，不需要深度）。
5. **成功判定 + 重试**：抬起后顶置相机看原位，东西还在就重抓 → 演示「停止和恢复」。
6. **急停**：发 `/a03_stop`（`std_msgs/Bool`）冻结在当前设定点；再发 false 继续。

## 7. 官方联调顺序（照做，别跳）

1. 通信 + 节点启动 → 2. 只读状态 → 3. 小幅低速关节控制 → 4. 末端位姿控制 → 5. 再接视觉/游戏逻辑。
先验证夹爪，再验证柔性段。周围清空，手边准备拔电源。

## 8. 明天问老师 / 厂商

1. 我们这台是标准夹爪还是旋转夹爪版？用哪个 SDK 包？
2. arm64 包在 RDK（TROS Humble）上装过吗？缺 ROS 包怎么补？
3. `enable: true` 是夹紧还是松开？夹爪开口多大、夹持力多大、能不能读夹爪状态？
4. 状态反馈的话题名和消息格式？反馈的是实测位姿还是目标值？
5. 让夹爪竖直朝下抓桌面，`roll/pitch/yaw` 填多少？
6. 工作空间两组范围（0.47/0.53、0.7275/0.7875）分别对应什么配置？
7. 重复定位精度实际多少？有没有现成的桌面抓取 demo 代码？
8. 急停 / 断电 / 通信中断时臂会怎样？有没有掉电保持？

## 9. 资料

- 厂商手册（含 SDK / GUI 下载）：见顶部链接
- 组织方 A03 资料（百度网盘）：见选手手册 A03 条目
- 无官方 GitHub。第三方参考：`kxj0258/feagine-mujoco-test`（转载的参数文档 + MuJoCo）、`mylzju/Lerobot-Feagine`（C++ SDK 接 LeRobot）
- 厂商合作论文 SkelWAM：arXiv 2609.21983（A03 + 外部/腕部 RGB 相机，夹爪离散开合）
