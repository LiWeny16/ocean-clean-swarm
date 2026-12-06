"""Find things sticking up from the table in the RealSense depth image.
detect() -> list of {px:[u,v], cam:[x,y,z] m, h: height above table m, area}. CLI: writes /tmp/rs_det.jpg overlay."""
import json, urllib.request, numpy as np, cv2
B = 'http://127.0.0.1:8099'
def grab():
    g = lambda p: urllib.request.urlopen(B + p, timeout=5).read()
    c = cv2.imdecode(np.frombuffer(g('/raw.jpg'), np.uint8), 1)
    ds = [cv2.imdecode(np.frombuffer(g('/depth.png'), np.uint8), cv2.IMREAD_UNCHANGED).astype(np.float32) for _ in range(3)]
    d = np.median(np.stack(ds), 0); K = json.loads(g('/intrinsics.json')); return c, d, K
def cloud(d, K):
    v, u = np.mgrid[0:d.shape[0], 0:d.shape[1]]; z = d / 1000.0
    return np.dstack([(u - K['cx']) * z / K['fx'], (v - K['cy']) * z / K['fy'], z])
def fit_plane(P, d, it=300, tol=0.006):
    pts = P[(d > 300) & (d < 2500)][::7]; rng = np.random.default_rng(0); best = (0, None)
    for _ in range(it):
        a, b, c = pts[rng.choice(len(pts), 3, replace=False)]; n = np.cross(b - a, c - a); ln = np.linalg.norm(n)
        if ln < 1e-9: continue
        n /= ln; k = int((np.abs((pts - a) @ n) < tol).sum())
        if k > best[0]: best = (k, (n, a))
    n, a = best[1]; inl = pts[np.abs((pts - a) @ n) < tol]
    c0 = inl.mean(0); n = np.linalg.svd(inl - c0)[2][2]
    if n @ c0 > 0: n = -n          # normal points from table toward the camera
    return n, c0, best[0] / len(pts)
def detect(hmin=0.022, hmax=0.15, amin=60, roi=None):
    c, d, K = grab(); P = cloud(d, K); n, c0, frac = fit_plane(P, d)
    h = (P - c0) @ n; h[d <= 0] = 0
    m = ((h > hmin) & (h < hmax)).astype(np.uint8)
    if roi is not None: mm = np.zeros_like(m); cv2.fillPoly(mm, [np.array(roi, np.int32)], 1); m &= mm
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    nlab, lab, st, cen = cv2.connectedComponentsWithStats(m, 8); out = []
    for i in range(1, nlab):
        if st[i, 4] < amin: continue
        sel = lab == i; hh = h[sel]; top = hh >= np.percentile(hh, 70)
        ys, xs = np.nonzero(sel); u, v = int(xs[top].mean()), int(ys[top].mean())
        out.append({'px': [u, v], 'cam': [round(float(x), 4) for x in P[sel][top].mean(0)], 'h': round(float(np.percentile(hh, 90)), 3), 'area': int(st[i, 4]), 'box': [int(x) for x in st[i, :4]]})
    return c, h, out, {'n': n.tolist(), 'c0': c0.tolist(), 'inlier_frac': round(frac, 2)}
if __name__ == '__main__':
    c, h, out, pl = detect(); print(pl)
    vis = c.copy(); vis[(h > 0.022) & (h < 0.15)] = (0.5 * vis[(h > 0.022) & (h < 0.15)] + np.array([0, 0, 120])).astype(np.uint8)
    for o in sorted(out, key=lambda o: -o['area']):
        x, y, w, hh = o['box']; cv2.rectangle(vis, (x, y), (x + w, y + hh), (0, 255, 255), 1); cv2.putText(vis, '%.0fcm' % (o['h'] * 100), (x, y - 2), 0, 0.4, (0, 255, 255), 1)
        print(o)
    cv2.imwrite('/tmp/rs_det.jpg', vis)
