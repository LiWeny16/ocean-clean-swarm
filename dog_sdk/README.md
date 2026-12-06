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

## 蓝色循环主持模式

worker 启动后默认担任大瓜主持。它读取主控 `/api/state`，根据真实得分、处罚、开赛和完赛事件编排播报。大瓜说话时根据狗机的语音播放事件安排动作、表情和灯光。说「退出主持人模式」可结束当前主持，再唤醒并说「进入主持人模式」即可回来。

**唤醒和追问**。用「大瓜大瓜」或 “hei siri” 唤醒，也可以把问题连在唤醒词后。大瓜回复后，18 秒内可以接着聊。说「等一下」、 “wait” 或直接开口提问，稳定的流式听写片段会打断正在播放的语音和后续台词。唤醒后可另起一句用普通话、英语、韩语、日语或粤语。播声使用狗机原生 TTS。

**转头和跟随**。唤醒时可用已校准的声源角度帮相机缩小找脸范围。锁到一张脸后，大瓜持续用相机修正头部的左右和俯仰。没有角度时从单个清晰人脸开始定位。新的唤醒会重新找人。场地空闲且测距有效时，「跟着我」请求全身跟随，「取消跟随」、比赛开始或 App 急停都会解除跟随。

**部署**。在狗机目录执行 `python3 local_voice.py install --multilingual`、`python3 face_roster.py download`、`python3 vision_follow.py download`，权重下载安装到狗机。声学角度可用 `python3 speaker_direction.py calibrate` 在现场标定。经本人同意，可用 `python3 face_roster.py enroll 小海豚 photo1.jpg photo2.jpg` 登记称呼。名单只保存本机特征向量，必须连续两帧匹配才会称呼对方。

**急停**。App 红色急停会停止机器狗并清空待播、动作和跟随。管理员可在主控管理页点「恢复机器狗主持」，主控会等待狗端确认。

### VLM 工具

| 工具 | 功能 |
| --- | --- |
| `get_game_state` | 读取裁判比分、倒计时、小车位置与近期事件 |
| `get_game_rules` | 获取分类、计分和触险规则 |
| `get_host_state` | 查询主持、语音和跟随状态 |
| `look_at_scene` | 取一帧狗机相机画面给 VLM 理解 |
| `scan_objects` | 在狗机上运行 YOLO，数人和识别常见物体 |
| `identify_speaker` | 在狗机本地辨认已登记的单个说话人 |
| `play_gesture` | 执行听众明确要求的点头、摆头、看向说话人或其他可用动作 |
| `start_follow`、`stop_follow` | 接受本人跟随请求，或立即取消跟随 |
| `set_host_mode` | 通过明确的语音指令进入或退出主持 |
| `list_tools` | 口头介绍大瓜当前的交互能力 |

模型先返回 SSE 文本或工具调用，设备执行工具后把结果交回原对话。说得出口的第一段到达后立即交给 TTS。App 急停和语音打断直接经过狗机控制层。
