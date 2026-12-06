# Vbot 机器狗接入端 (`dog_sdk`)

运行于 Vbot 机器狗 (`192.168.1.116`) 本机，通过统一 WebSocket 通道 `ws://192.168.1.117:8765/ws/dog` 接收 RDK S100 游戏进度事件，调用本地 ROS2 Humble (`ROS_DOMAIN_ID=178`) 实现：
- **较大音量中文语音播报**：`/volume_control` + `/set_speak`
- **机器狗面部表情动画**：`/display_node/play_emotion`
- **机身灯效反馈**：`/light_node/control`
- **头部与原地庆祝动作**：`/head_action` + `/vel_cmd`（仅在 `RL_TROT` 站立态下做安全小幅原地摆动）

## 一键部署并启动

```bash
cd board
uv run --with paramiko python ../dog_sdk/deploy_to_dog.py
```

或在机器狗上手动运行：
```bash
cd /userdata/vbot/dog_sdk
bash run_vbot.sh --hub ws://192.168.1.117:8765/ws/dog
```

## 模型解说

在机器狗的 `dog_sdk` 目录中放置权限为 `0600` 的 `commentary.local.json`。配置包含 OpenAI 兼容的 HTTPS `base_url`、模型 ID `model` 和访问密钥 `api_key`。部署脚本保留本机这份配置。运行 `python3 model_commentary.py` 可以只验证模型返回的点评文字。

配置生效后，机器狗先播报裁判原文，再为开赛、加油、得分、触险或完赛补一句简短点评。模型只收到比赛事件类型。它的回复作为语音合成输入。超时、连续来事件或返回格式有误时，裁判播报继续正常工作。
