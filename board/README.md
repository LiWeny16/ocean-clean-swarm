# Ocean Board (`192.168.1.221`)

RDK S100 主控核心模块，参见根目录 [README.md](../README.md)。

```bash
uv sync --extra dev
uv run --extra dev pytest
uv run ocean-board --camera mock
```

地图来源、管理员 PIN、机械臂标定要求和演示识别器限制见 [确认地图与 v2 规则](../docs/maps/blue-cycle/README.md)。
