"""Generate printable ArUco tags using the arena configuration."""

from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np

from ocean_board.config import load_config

DPI = 300
MM_TO_PX = DPI / 25.4


def mm(val: float) -> int:
    return int(round(val * MM_TO_PX))


def build_tile(aruco_dict: cv2.aruco.Dictionary, marker_id: int, label: str, size_mm: float = 20.0) -> np.ndarray:
    core_px = mm(size_mm)
    pad_px = mm(4.0)
    footer_px = mm(6.0)

    marker = cv2.aruco.generateImageMarker(aruco_dict, marker_id, core_px)
    tile_w = core_px + 2 * pad_px
    tile_h = core_px + 2 * pad_px + footer_px
    tile = np.full((tile_h, tile_w), 255, dtype=np.uint8)
    tile[pad_px : pad_px + core_px, pad_px : pad_px + core_px] = marker

    # Thin cutting guide border
    cv2.rectangle(tile, (0, 0), (tile_w - 1, tile_h - 1), 180, 1)
    cv2.putText(
        tile,
        f"{label} (ID {marker_id}) FRONT^",
        (pad_px, core_px + pad_px + mm(4.5)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.42,
        0,
        1,
        cv2.LINE_AA,
    )
    return tile


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate ArUco tags from arena.yaml")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--out", type=Path, default=Path("output/markers"))
    parser.add_argument("--size-mm", type=float, help="Override the configured marker size")
    args = parser.parse_args()

    cfg = load_config(args.config)
    size_mm = args.size_mm if args.size_mm is not None else cfg.camera.marker_size_m * 1000
    if mm(size_mm) < 6:
        parser.error("Marker size is too small for the printed pattern")

    args.out.mkdir(parents=True, exist_ok=True)
    aruco_dict = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, cfg.camera.aruco_dict))
    specs = [(car.marker_id, car_id) for car_id, car in cfg.cars.items()]
    specs.extend(zip(cfg.arena.corner_marker_ids, ("CORNER-BL", "CORNER-BR", "CORNER-TR", "CORNER-TL"), strict=True))

    tiles: list[np.ndarray] = []
    for mid, label in specs:
        tile = build_tile(aruco_dict, mid, label, size_mm=size_mm)
        out_file = args.out / f"marker_{mid:02d}_{label}.png"
        cv2.imwrite(str(out_file), tile)
        tiles.append(tile)

    # Compose A4 printable sheet (210mm x 297mm @ 300 DPI)
    a4_w, a4_h = mm(210.0), mm(297.0)
    sheet = np.full((a4_h, a4_w), 255, dtype=np.uint8)
    cv2.putText(
        sheet,
        f"Ocean Clean Swarm - {size_mm:.0f}mm x {size_mm:.0f}mm ArUco (Print at 100% scale / 300 DPI)",
        (mm(15), mm(18)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.65,
        0,
        2,
        cv2.LINE_AA,
    )

    x_cursor, y_cursor = mm(15), mm(28)
    gap = mm(10)
    for tile in tiles:
        th, tw = tile.shape
        if x_cursor + tw > a4_w - mm(15):
            x_cursor = mm(15)
            y_cursor += th + gap
        sheet[y_cursor : y_cursor + th, x_cursor : x_cursor + tw] = tile
        x_cursor += tw + gap

    sheet_path = args.out / "A4_markers_sheet_300dpi.png"
    cv2.imwrite(str(sheet_path), sheet)
    print(f"Generated {len(tiles)} markers and A4 sheet at: {args.out.resolve()}")


if __name__ == "__main__":
    main()
