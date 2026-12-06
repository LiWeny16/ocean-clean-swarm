"""Find the A03 gripper tip in the RealSense image: dark pixels that changed vs the arm-upright background,
connected to the arm base; tip = farthest point along the arm (geodesic) from the base."""
import json, numpy as np, cv2
from collections import deque
OUT = '/opt/arm-station/a03cal'
def load_bg(): return cv2.imread(OUT + '/bg.jpg'), np.load(OUT + '/bg.npy'), json.load(open(OUT + '/plane.json'))
def find_tip(c, d, K, bgc, bgd, pl, base_px=(291, 251)):
    import rs_detect as R
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV); dark = hsv[..., 2] < 95
    diff = cv2.absdiff(cv2.GaussianBlur(c, (5, 5), 0), cv2.GaussianBlur(bgc, (5, 5), 0)).max(2) > 35
    m = (dark & diff).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8)); m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    cv2.circle(m, base_px, 45, 1, -1)                      # the base itself never changes; seed region
    nl, lab = cv2.connectedComponents(m, connectivity=8); arm = (lab == lab[base_px[1], base_px[0]])
    s = arm[::2, ::2]; H, W = s.shape; dist = -np.ones((H, W), np.int32); q = deque([(base_px[1] // 2, base_px[0] // 2)]); dist[q[0]] = 0
    while q:
        y, x = q.popleft()
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            yy, xx = y + dy, x + dx
            if 0 <= yy < H and 0 <= xx < W and s[yy, xx] and dist[yy, xx] < 0: dist[yy, xx] = dist[y, x] + 1; q.append((yy, xx))
    if dist.max() < 40: return None
    far = dist >= dist.max() - 6; ys, xs = np.nonzero(far); u, v = int(xs.mean() * 2), int(ys.mean() * 2)
    P = R.cloud(d.astype(np.float32), K); n, c0 = np.array(pl['n']), np.array(pl['c0'])
    near = (dist >= dist.max() - 14); near = cv2.resize(near.astype(np.uint8), (c.shape[1], c.shape[0]), interpolation=cv2.INTER_NEAREST).astype(bool) & (d > 0) & (bgd - d > 15)
    if near.sum() < 8: return {'px': (u, v), 'cam': None, 'h': None, 'len': int(dist.max())}
    pts = P[near]; zz = np.median(pts[:, 2]); pts = pts[np.abs(pts[:, 2] - zz) < 0.06]; x = pts.mean(0)
    return {'px': (u, v), 'cam': x.tolist(), 'h': float((x - c0) @ n), 'len': int(dist.max()), 'mask': arm}
if __name__ == '__main__':
    import sys; sys.path.insert(0, '/opt/arm-station'); import urllib.request
    K = json.loads(urllib.request.urlopen('http://127.0.0.1:8099/intrinsics.json').read()); bgc, bgd, pl = load_bg(); S = json.load(open(OUT + '/samples.json')); tiles = []
    for r in S:
        c = cv2.imread('%s/%s_raw.jpg' % (OUT, r['name'])); d = np.load('%s/%s_d.npy' % (OUT, r['name'])).astype(np.float32); t = find_tip(c, d, K, bgc, bgd, pl)
        if t is None: print(r['name'], 'none'); continue
        vis = c.copy(); vis[t['mask']] = (0.6 * vis[t['mask']] + np.array([0, 100, 0])).astype(np.uint8) if 'mask' in t else vis[t.get('mask', np.zeros(c.shape[:2], bool))]
        cv2.circle(vis, t['px'], 6, (0, 0, 255), 2); cv2.putText(vis, '%s h=%s cmdz=%.2f' % (r['name'], None if t['h'] is None else '%.2f' % t['h'], r['p_cmd'][2]), (5, 20), 0, 0.6, (0, 255, 255), 2)
        tiles.append(cv2.resize(vis, (320, 240))); r['cam2'] = t['cam']; r['h2'] = t['h']; r['px2'] = t['px']
        print(r['name'], t['px'], None if t['h'] is None else round(t['h'], 3), 'cmd z', r['p_cmd'][2], 'meas z', r['p_meas'][2])
    json.dump(S, open(OUT + '/samples2.json', 'w'))
    for k in range(0, 2):
        tl = tiles[k * 15:k * 15 + 12]; rows = [np.hstack(tl[i:i + 4]) for i in range(0, len(tl) - 3, 4)]; cv2.imwrite('/tmp/tip_sheet%d.jpg' % k, np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 75])
