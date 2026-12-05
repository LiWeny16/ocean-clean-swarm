# Vbot 机器狗接入端 (`dog_sdk`)

运行于 Vbot 机器狗 (`192.168.1.116`) 本机，通过统一 WebSocket 通道 `ws://192.168.1.221:8765/ws/dog` 接收 RDK S100 游戏进度事件，调用本地 ROS2 Humble (`ROS_DOMAIN_ID=178`) 实现：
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
bash run_vbot.sh --hub ws://192.168.1.221:8765/ws/dog
```
