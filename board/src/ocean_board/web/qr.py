from __future__ import annotations

import re

import cv2

from ocean_board.config import AppConfig

_SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9.\-:]+$")


def resolve_lan_host(config: AppConfig, host_header: str | None = None) -> str:
    """Resolve the best LAN host for QR URLs, avoiding loopback addresses."""
    candidate = ""
    if host_header:
        raw = host_header.strip()
        if raw.startswith("[") and "]" in raw:
            candidate = raw[1 : raw.index("]")]
        elif ":" in raw:
            candidate = raw.rsplit(":", 1)[0]
        else:
            candidate = raw
    if (
        candidate
        and _SAFE_HOST_RE.match(candidate)
        and candidate not in ("127.0.0.1", "localhost", "::1", "0.0.0.0")
    ):
        return candidate
    return config.network.rdk_ip


def build_play_url(
    config: AppConfig,
    host_header: str | None = None,
    port: int | None = None,
) -> str:
    """Build the LAN HTTP URL for players scanning the QR code."""
    host = resolve_lan_host(config, host_header)
    listen_port = port or config.network.web_port
    if listen_port == 80:
        return f"http://{host}/play"
    return f"http://{host}:{listen_port}/play"


def generate_qr_svg(text: str, quiet: int = 4) -> str:
    """Generate a crisp, offline SVG QR code using OpenCV's built-in QRCodeEncoder."""
    encoder = cv2.QRCodeEncoder_create()
    matrix = encoder.encode(text)
    rows, cols = matrix.shape
    total_w = cols + quiet * 2
    total_h = rows + quiet * 2

    # Merge contiguous dark modules per row into horizontal SVG rects for compact output.
    rects: list[str] = []
    for y in range(rows):
        x = 0
        row_data = matrix[y]
        while x < cols:
            if row_data[x] == 0:
                start = x
                while x < cols and row_data[x] == 0:
                    x += 1
                rects.append(f"M{start + quiet},{y + quiet}h{x - start}v1h-{x - start}z")
            else:
                x += 1

    path_d = "".join(rects)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total_w} {total_h}" '
        f'shape-rendering="crispEdges" role="img" aria-label="QR Code">'
        f'<rect width="{total_w}" height="{total_h}" fill="#ffffff"/>'
        f'<path d="{path_d}" fill="#0f293a"/>'
        f"</svg>"
    )
