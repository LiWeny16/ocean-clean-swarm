# Ocean Board (`192.168.1.117`)

RDK S100 主控核心模块，参见根目录 [README.md](../README.md)。

```bash
uv sync --extra dev
uv run --extra dev pytest
uv run ocean-board --camera mock
```

地图来源、管理员 PIN、机械臂标定要求和演示识别器限制见 [确认地图与 v2 规则](../docs/maps/blue-cycle/README.md)。

## RDK S100 开机自启

`ocean-board` 同时提供 WebSocket Hub、UDP 发现和裁判大屏。将 `board/` 部署到默认路径并同步虚拟环境后，在 RDK S100 安装和启用服务。

```bash
sudo install -m 0644 /opt/ocean-clean-swarm/board/systemd/ocean-board.service /etc/systemd/system/ocean-board.service
sudo systemctl daemon-reload
sudo systemctl enable --now ocean-board.service
```

服务使用已部署的 `config/arena.yaml` 和 `.venv`，异常退出后由 systemd 重启。用 `systemctl status ocean-board.service` 和 `journalctl -u ocean-board.service -b` 检查状态及启动日志。配置比赛管理 PIN 时，将 `OCEAN_ADMIN_PIN` 存放在仅 root 可读的 `/etc/default/ocean-board`。
