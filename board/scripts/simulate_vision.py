"""Software verification & simulation of the RDK S100 vision pipeline (MarkerTracker + FieldDetector).

Tests:
  1. Frozen 2D PNG markers & A4 sheet in assets/markers/2d/
  2. 3D-printed ArUco STL tiles (A1..A5) in assets/markers/3d/
  3. Full RDK S100 MarkerTracker + FieldDetector simulation across 1280x720 and 1920x1080
     synthetic overhead Gemini 335 arena frames (with 360-deg rotation sweep, tilt, blur, and timing).

Usage:
  cd board
  uv run python scripts/simulate_vision.py
"""

from __future__ import annotations

import json
import math
import struct
import time
from pathlib import Path

import cv2
import numpy as np

from ocean_board.config import load_config
from ocean_board.vision.camera import MockArenaBackend
from ocean_board.vision.field_detector import FieldDetector
from ocean_board.vision.marker_tracker import MarkerTracker


def load_stl_top_patch(stl_path: Path, size_px: int = 240, tile_span_mm: float = 36.0) -> np.ndarray:
    """Rasterize the top (Z > 1.3 mm) raised black ArUco pattern from a 3D STL tile onto the crown pad."""
    with open(stl_path, "rb") as f:
        f.read(80)
        count = struct.unpack("<I", f.read(4))[0]
        dt = np.dtype(
            [
                ("normal", "<f4", (3,)),
                ("v1", "<f4", (3,)),
                ("v2", "<f4", (3,)),
                ("v3", "<f4", (3,)),
                ("attr", "<u2"),
            ]
        )
        data = np.fromfile(f, dtype=dt, count=count)

    patch = np.full((size_px, size_px, 3), 255, dtype=np.uint8)
    cv2.circle(patch, (size_px // 2, size_px // 2), int(size_px * 0.49), (24, 50, 228), -1)
    pad = int(round((tile_span_mm - 24.4) / 2.0 / tile_span_mm * size_px))
    cv2.rectangle(patch, (pad, pad), (size_px - pad, size_px - pad), (248, 248, 248), -1)

    half = tile_span_mm / 2.0
    tris = np.stack([data["v1"], data["v2"], data["v3"]], axis=1)
    top_tris = tris[tris[:, :, 2].mean(axis=1) > 1.3]
    for tri in top_tris:
        x0 = int(round((half - tri[:, 0].max()) / tile_span_mm * size_px))
        x1 = int(round((half - tri[:, 0].min()) / tile_span_mm * size_px))
        y0 = int(round((half + tri[:, 1].min()) / tile_span_mm * size_px))
        y1 = int(round((half + tri[:, 1].max()) / tile_span_mm * size_px))
        cv2.rectangle(
            patch,
            (max(0, x0), max(0, y0)),
            (min(size_px - 1, x1), min(size_px - 1, y1)),
            (22, 22, 22),
            -1,
        )
    return patch


def verify_2d_assets(assets_dir: Path, aruco_dict: cv2.aruco.Dictionary) -> None:
    detector = cv2.aruco.ArucoDetector(aruco_dict, cv2.aruco.DetectorParameters())
    manifest = json.loads((assets_dir / "manifest.json").read_text(encoding="utf-8"))

    print("=== 1. Verifying Frozen 2D PNG Assets ===")
    for entry in manifest["cars"] + manifest["arena_corners"]:
        png_rel = entry.get("png_2d")
        if not png_rel:
            continue
        mid = entry["marker_id"]
        img = cv2.imread(str(assets_dir / png_rel), cv2.IMREAD_GRAYSCALE)
        assert img is not None, f"Failed to read {png_rel}"
        corners, ids, _ = detector.detectMarkers(img)
        detected = ids.flatten().tolist() if ids is not None else []
        assert detected == [mid], f"Expected {[mid]} in {png_rel}, got {detected}"
        c0, c1 = corners[0][0][0], corners[0][0][1]
        assert abs(c0[1] - c1[1]) < 2.0 and c1[0] > c0[0], f"Unexpected orientation in {png_rel}"
        print(
            f"  [PASS] {png_rel:32s} -> ID={detected[0]:2d}, "
            f"top_edge=({c0[0]:.1f},{c0[1]:.1f})->({c1[0]:.1f},{c1[1]:.1f})"
        )

    sheet_path = assets_dir / manifest["vehicle_print_sheet"]["png"]
    sheet = cv2.imread(str(sheet_path), cv2.IMREAD_GRAYSCALE)
    assert sheet is not None, f"Failed to read {sheet_path}"
    _, s_ids, _ = detector.detectMarkers(sheet)
    s_set = sorted(s_ids.flatten().tolist()) if s_ids is not None else []
    car_ids = sorted(entry["marker_id"] for entry in manifest["cars"])
    assert s_set == car_ids, f"A4 sheet mismatch: {s_set} vs {car_ids}"
    print(f"  [PASS] {sheet_path.name} -> detected {s_set}")


def verify_3d_stl_tiles(repo_root: Path, aruco_dict: cv2.aruco.Dictionary) -> dict[int, np.ndarray]:
    detector = cv2.aruco.ArucoDetector(aruco_dict, cv2.aruco.DetectorParameters())
    assets_dir = repo_root / "assets" / "markers"
    manifest = json.loads((assets_dir / "manifest.json").read_text(encoding="utf-8"))
    patches: dict[int, np.ndarray] = {}

    print("\n=== 2. Verifying 3D-Printed ArUco STL Tiles (A1..A5) ===")
    for entry in manifest["cars"]:
        mid = entry["marker_id"]
        stl_path = assets_dir / entry["stl_3d_combined"]
        patch = load_stl_top_patch(stl_path, size_px=240, tile_span_mm=36.0)
        patches[mid] = patch
        gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
        corners, ids, _ = detector.detectMarkers(gray)
        detected = ids.flatten().tolist() if ids is not None else []
        assert detected == [mid], f"Expected {[mid]} in {stl_path.name}, got {detected}"
        c0, c1 = corners[0][0][0], corners[0][0][1]
        assert abs(c0[1] - c1[1]) < 4.0 and c1[0] > c0[0], f"Orientation error on {stl_path.name}"
        print(
            f"  [PASS] {stl_path.name:30s} -> ID={detected[0]}, "
            f"FRONT(-Y) top_edge=({c0[0]:.1f},{c0[1]:.1f})->({c1[0]:.1f},{c1[1]:.1f})"
        )
    return patches


def rotate_patch_for_yaw(patch: np.ndarray, yaw_deg: float) -> np.ndarray:
    h, w = patch.shape[:2]
    mat = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), yaw_deg - 90.0, 1.0)
    return cv2.warpAffine(patch, mat, (w, h), borderValue=(220, 230, 235))


def build_synthetic_arena_frame(
    cfg,
    patches_3d: dict[int, np.ndarray],
    gt_cars: dict[str, tuple[float, float, float]],
    img_w: int,
    img_h: int,
    corner_world_m: float = 0.04,
    blur_sigma: float = 0.35,
) -> np.ndarray:
    """Render a 2000 px/m SeaArena canvas and warp once to target camera resolution."""
    px_per_m = 2000
    cw, ch = int(round(cfg.arena.width_m * px_per_m)), int(round(cfg.arena.height_m * px_per_m))
    pad_px = int(0.08 * px_per_m)
    padded = np.full((ch + 2 * pad_px, cw + 2 * pad_px, 3), 232, dtype=np.uint8)

    def w2p(x: float, y: float) -> tuple[int, int]:
        return int(round(x * px_per_m)) + pad_px, int(round((cfg.arena.height_m - y) * px_per_m)) + pad_px

    hx0, hy0, hx1, hy1 = cfg.arena.harbor_rect
    cv2.rectangle(padded, w2p(hx0, hy1), w2p(hx1, hy0), (210, 222, 230), -1)
    for isl in cfg.arena.islands:
        ix0, iy0, ix1, iy1 = isl.rect
        cv2.rectangle(padded, w2p(ix0, iy1), w2p(ix1, iy0), (140, 165, 155), -1)
    wp = cfg.arena.whirlpool
    cv2.ellipse(padded, w2p(wp.cx, wp.cy), (int(wp.rx * px_per_m), int(wp.ry * px_per_m)), 0, 0, 360, (195, 200, 230), -1)
    for z in cfg.arena.zones.values():
        pts = np.array([w2p(x, y) for x, y in z.polygon], dtype=np.int32)
        cv2.polylines(padded, [pts], True, (170, 185, 205), 5)

    aruco_dict = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, cfg.camera.aruco_dict))
    c_px = int(round(corner_world_m * px_per_m))
    for mid, wx, wy in [
        (10, 0.0, 0.0),
        (11, cfg.arena.width_m, 0.0),
        (12, cfg.arena.width_m, cfg.arena.height_m),
        (13, 0.0, cfg.arena.height_m),
    ]:
        m_img = cv2.cvtColor(cv2.aruco.generateImageMarker(aruco_dict, mid, c_px), cv2.COLOR_GRAY2BGR)
        m_img = cv2.copyMakeBorder(m_img, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        cx, cy = w2p(wx, wy)
        h2, w2 = m_img.shape[:2]
        padded[cy - h2 // 2 : cy - h2 // 2 + h2, cx - w2 // 2 : cx - w2 // 2 + w2] = m_img

    tile_px = int(round(0.036 * px_per_m))
    helmet_r = int(round(0.037 * px_per_m))
    for cid, (wx, wy, yaw) in gt_cars.items():
        mid = cfg.cars[cid].marker_id
        p_hi = cv2.resize(patches_3d[mid], (tile_px, tile_px), interpolation=cv2.INTER_AREA)
        rot = rotate_patch_for_yaw(p_hi, yaw)
        cx, cy = w2p(wx, wy)
        cv2.circle(padded, (cx, cy), helmet_r, (24, 50, 228), -1)
        mask = np.zeros((tile_px, tile_px), dtype=np.uint8)
        cv2.circle(mask, (tile_px // 2, tile_px // 2), tile_px // 2 - 1, 255, -1)
        roi = padded[cy - tile_px // 2 : cy - tile_px // 2 + tile_px, cx - tile_px // 2 : cx - tile_px // 2 + tile_px]
        roi[mask > 0] = rot[mask > 0]

    for bgr, tx, ty in [
        ((230, 120, 20), 1.58, 0.68),
        ((20, 210, 220), 1.48, 0.31),
        ((210, 40, 200), 1.58, 0.31),
    ]:
        cv2.circle(padded, w2p(tx, ty), 30, bgr, -1)

    ph, pw = padded.shape[:2]
    src_pts = np.array([[0, 0], [pw, 0], [pw, ph], [0, ph]], dtype=np.float32)
    dst_pts = np.array(
        [
            [img_w * 0.05, img_h * 0.04],
            [img_w * 0.94, img_h * 0.07],
            [img_w * 0.97, img_h * 0.95],
            [img_w * 0.03, img_h * 0.92],
        ],
        dtype=np.float32,
    )
    M = cv2.getPerspectiveTransform(src_pts, dst_pts)
    frame = cv2.warpPerspective(padded, M, (img_w, img_h), flags=cv2.INTER_AREA, borderValue=(220, 220, 220))
    if blur_sigma > 0:
        frame = cv2.GaussianBlur(frame, (0, 0), blur_sigma)
    return frame


def main() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    assets_dir = repo_root / "assets" / "markers"
    cfg = load_config()
    aruco_dict = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, cfg.camera.aruco_dict))

    verify_2d_assets(assets_dir, aruco_dict)
    patches_3d = verify_3d_stl_tiles(repo_root, aruco_dict)

    print("\n=== 3. Simulating RDK S100 MarkerTracker + FieldDetector ===")
    gt_cars = {
        "A1": (0.28, 0.62, 0.0),
        "A2": (0.62, 0.25, 42.0),
        "A3": (1.05, 0.70, -125.0),
        "A4": (1.24, 0.28, 90.0),
    }

    for label, w, h, save_vis in [
        ("1280x720 (arena.yaml default, 20mm car / 40mm corner)", 1280, 720, False),
        ("1920x1080 (Gemini 335 FHD, 20mm car / 40mm corner)", 1920, 1080, True),
    ]:
        print(f"\n--- Scenario: {label} ---")
        frame = build_synthetic_arena_frame(cfg, patches_3d, gt_cars, w, h)
        tracker = MarkerTracker(cfg)
        field = FieldDetector(cfg, pixel_to_world=tracker.pixel_to_world)

        t0 = time.perf_counter()
        poses = tracker.track(frame)
        trash = field.detect_trash(frame)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        print(f"  Calibrated={tracker.calibrated}, pipeline latency={dt_ms:.1f} ms")

        for cid, (gx, gy, gyaw) in gt_cars.items():
            p = poses[cid]
            if p.visible:
                err_cm = math.hypot(p.x - gx, p.y - gy) * 100.0
                dyaw = (p.yaw_deg - gyaw + 180.0) % 360.0 - 180.0
                print(
                    f"  {cid}: visible=True  pred=({p.x:.3f}, {p.y:.3f}, {p.yaw_deg:6.1f}deg) "
                    f"gt=({gx:.3f}, {gy:.3f}, {gyaw:6.1f}deg) | err={err_cm:.1f}cm, dyaw={dyaw:+.1f}deg"
                )
            else:
                print(f"  {cid}: visible=False")
        print(f"  Trash detected ({len(trash)}):", [(t.trash_type, t.zone, t.potential_points) for t in trash])

        # 360-degree sweep benchmark (every 30 deg)
        hits, total = 0, 0
        for yaw_off in range(0, 360, 30):
            sweep_gt = {cid: (x, y, ((yaw_off + i * 17 + 180) % 360) - 180) for i, (cid, (x, y, _)) in enumerate(gt_cars.items())}
            f_sweep = build_synthetic_arena_frame(cfg, patches_3d, sweep_gt, w, h)
            p_sweep = tracker.track(f_sweep)
            for cid in gt_cars:
                total += 1
                if p_sweep[cid].visible:
                    hits += 1
        print(f"  360-deg rotation sweep ({w}x{h}): {hits}/{total} ({hits / total * 100.0:.1f}%)")

        if save_vis:
            vis = frame.copy()
            corners, ids = tracker._detect(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
            if ids is not None:
                cv2.aruco.drawDetectedMarkers(vis, corners, ids)
            inv_h = np.linalg.inv(tracker._homography)
            for cid, p in poses.items():
                if p.visible:
                    pt = cv2.perspectiveTransform(np.array([[[p.x, p.y]]], dtype=np.float32), inv_h)[0][0]
                    px, py = int(round(pt[0])), int(round(pt[1]))
                    cv2.putText(vis, f"{cid} ({p.x:.2f},{p.y:.2f}) {p.yaw_deg:.0f}deg", (px - 60, py - 26), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (0, 110, 255), 2)
            for item in trash:
                pt = cv2.perspectiveTransform(np.array([[[item.x, item.y]]], dtype=np.float32), inv_h)[0][0]
                px, py = int(round(pt[0])), int(round(pt[1]))
                cv2.putText(vis, f"{item.trash_type}@{item.zone}={item.potential_points}pt", (px - 50, py + 28), cv2.FONT_HERSHEY_SIMPLEX, 0.46, (0, 150, 0), 2)
            out_vis = repo_root / "board" / "output" / "sim_rdk_vision_1080p.png"
            out_vis.parent.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(out_vis), vis)

    print("\n=== 4. Running Built-in MockArenaBackend Check ===")
    cam = MockArenaBackend(cfg.camera)
    cam.start()
    pkt = cam.read()
    tracker = MarkerTracker(cfg)
    mock_poses = tracker.track(pkt.color_bgr)
    print("  MockArenaBackend calibrated:", tracker.calibrated)
    for cid in cfg.cars:
        print(f"  {cid}: {mock_poses[cid]}")


if __name__ == "__main__":
    main()
