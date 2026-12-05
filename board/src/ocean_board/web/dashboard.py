from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Callable

from ocean_board.config import AppConfig

logger = logging.getLogger(__name__)


def render_dashboard_html(config: AppConfig) -> str:
    template = (Path(__file__).parent / "static" / "dashboard.html").read_text(
        encoding="utf-8"
    )
    return (
        template.replace(
            "__ARENA_JSON__",
            json.dumps(config.arena.model_dump(), ensure_ascii=False).replace(
                "<", "\\u003c"
            ),
        )
        .replace("__CAR_SIZE__", str(config.penalty.car_size_m))
        .replace(
            "__SPAWNS_JSON__",
            json.dumps({cid: c.spawn for cid, c in config.cars.items()}),
        )
        .replace("__WS_PORT__", str(config.network.ws_port))
    )


class DashboardServer:
    """Lightweight asyncio HTTP server serving the 《蓝色循环》 referee & spectator UI."""

    def __init__(
        self,
        config: AppConfig,
        state_provider: Callable[[str | None], dict[str, Any]],
    ) -> None:
        self._config = config
        self._state_provider = state_provider
        self._server: asyncio.AbstractServer | None = None

    async def start(self) -> None:
        self._server = await asyncio.start_server(
            self._handle_client,
            self._config.network.ws_host,
            self._config.network.web_port,
        )
        logger.info(
            "Referee Web Dashboard listening on http://%s:%d",
            self._config.network.ws_host,
            self._config.network.web_port,
        )

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            raw_line = await asyncio.wait_for(reader.readline(), timeout=3.0)
            if not raw_line:
                return
            parts = raw_line.decode("utf-8", errors="ignore").split()
            path = parts[1] if len(parts) >= 2 else "/"
            # Drain HTTP headers
            while True:
                line = await asyncio.wait_for(reader.readline(), timeout=2.0)
                if not line or line in (b"\r\n", b"\n"):
                    break

            if path.startswith("/api/state"):
                body = json.dumps(
                    self._state_provider(None), ensure_ascii=False
                ).encode("utf-8")
                ctype = "application/json; charset=utf-8"
            elif path == "/static/maps/blue_cycle_preview.png":
                body = (
                    Path(__file__).parent / "static/maps/blue_cycle_preview.png"
                ).read_bytes()
                ctype = "image/png"
            else:
                body = render_dashboard_html(self._config).encode("utf-8")
                ctype = "text/html; charset=utf-8"

            headers = (
                "HTTP/1.1 200 OK\r\n"
                f"Content-Type: {ctype}\r\n"
                f"Content-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
            writer.write(headers + body)
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
