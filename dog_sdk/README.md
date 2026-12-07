# Vbot 机器狗接入端 (`dog_sdk`)

Vbot 通过 `ws://192.168.1.117:8765/ws/dog` 接收 RDK S100 游戏事件。狗机地址由现场网络分配，可在主控日志的 `Robot Dog connected from` 记录中查看。狗端使用 ROS2 Humble（`ROS_DOMAIN_ID=178`）提供以下反馈。
- **较大音量中文语音播报**：`/volume_control` + `/set_speak`
- **机器狗面部表情动画**：`/display_node/play_emotion`
- **机身灯效反馈**：`/light_node/control`
- **比赛配乐**通过 `/audio/play_pcm` 在狗机扬声器播放。

## 部署和启动

在开发机运行以下命令，上传程序、配乐和服务文件。

```bash
cd board
uv run --with paramiko python ../dog_sdk/deploy_to_dog.py
```

登录狗机的 `vbot` 账号，首次安装用户服务。若已有旧版手动启动的 Worker，先在原终端结束该进程，再启动服务。后续部署了新版程序后，执行 `systemctl --user restart ocean-vbot.service` 加载更新。

```bash
cd /userdata/vbot/dog_sdk
mkdir -p ~/.config/systemd/user
install -m 644 ocean-vbot.service ~/.config/systemd/user/
systemctl --user daemon-reload
loginctl --no-ask-password enable-linger
systemctl --user enable --now ocean-vbot.service
```

这台狗重启时会清空 `/var/lib/systemd/linger`。厂商开机入口 `/userdata/vbot/init.sh` 位于持久分区，由系统以 `vbot` 身份执行。首次配置时，将下方内容保存为该文件并执行 `chmod +x /userdata/vbot/init.sh`。如果已有 `init.sh`，保留原有命令，将启动脚本的调用加入正常开机执行路径，放在最后的 `exit` 或 `exec` 之前。

```sh
#!/bin/sh
nohup /bin/sh /userdata/vbot/dog_sdk/start_vbot_on_boot.sh </dev/null >/dev/null 2>&1 &
```

开机脚本为 `vbot` 账号启用 linger，用户管理器随即启动已启用的主持服务。若登录服务尚未就绪，脚本间隔 3 秒重试，最多尝试 20 次。Worker 与主控断线后会重试连接，进程退出后由 systemd 在 5 秒后重启。急停状态跨重连保留，在线后由管理员点「恢复机器狗主持」。

```bash
systemctl --user status ocean-vbot.service
journalctl --user -u ocean-vbot.service -n 50 --no-pager
```

手动调试时，先停止服务，再用相同的启动脚本在前台运行。结束调试后按 `Ctrl+C` 并执行 `systemctl --user start ocean-vbot.service`。启动脚本通过文件锁保证同一账号只运行一个 Worker。

```bash
systemctl --user stop ocean-vbot.service
cd /userdata/vbot/dog_sdk
bash run_vbot.sh --hub ws://192.168.1.117:8765/ws/dog
```

## 主持与实时解说

大瓜启动后一直担任主持兼解说。观众可以直接问「地瓜的规则」「瓶盖送到哪」「为什么红灯」或「同分怎么办」。问「地瓜二号现在多少分」会读出裁判记录的该车积分和名次。泡沫进绿色区得 2 分，瓶盖进红色区得 4 分，渔网进紫色区得 6 分。

比赛进入 `running` 后，狗机扬声器循环播放随包的原创小调鼓组和铜管战斗配乐 `arena_theme.wav`。游戏解说和观众问答会暂时独占扬声器，说完音乐接着播放。暂停、终场、急停或裁判数据中断时，Worker 停止向 `/audio/play_pcm` 发送音乐。最后十五秒会口头提醒，最后三秒按裁判时钟逐秒播放升高的提示音。下一局从曲首播放。

开赛、暂停、继续和终场都由主控比赛状态的变化触发。同一状态重复到达只播一次。大瓜从 `/api/state` 读取裁判计分、回收件数、罚停和剩余时间。得分时播报车号、回收物、本次加分和新总分。比如上一帧地瓜2号有 6 分，下一帧裁判记录它回收一个瓶盖并达到 10 分，大瓜会说「地瓜2号回收瓶盖，加4分，现在10分」。终场按裁判排行榜播报冠军积分或并列名次。

**唤醒和追问**。对着狗说「大头大头」或「大瓜大瓜」，狗会答「我在，船长！」。也可以直接说「大头大头，现在谁领先？」或问「这个游戏怎么玩？」。回答后有 18 秒可以追问，说「等一下」可以打断。狗端用现场麦克风和本地识别器听取问话，兼容厂商上报的同名唤醒事件。唤醒应答随包保存在 `arena_wake.wav`，直接在机身扬声器播放。规则和比分由本地程序生成，原生 TTS 通过预检后播出。

**部署识别模型**。在狗机项目目录运行 `python3 local_voice.py install --multilingual`。程序从 `/raw_audio_dump` 的物理麦克风通道接收声音。

**急停与恢复**。App 急停会停止狗机、清空播报，并保存急停记录。管理员点「恢复机器狗主持」后恢复收音、回答和配乐，机身运动锁独立保持。常规网络断线只暂停主持；重连时按主控状态恢复。规则问答和赛中播报均在原地完成。
