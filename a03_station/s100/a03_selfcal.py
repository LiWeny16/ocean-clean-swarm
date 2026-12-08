"""A03 <-> RealSense self-calibration. bg: store background depth (arm straight up).
run: arm visits cal_* poses; at each, the gripper tip is found as the lowest part of what changed vs background.
Fits cam xyz -> commanded tip xyz (affine) and saves a03_cam_map.json."""
import json, sys, time, urllib.request, numpy as np, cv2
sys.path.insert(0, '/opt/arm-station'); import rs_detect as R
X5 = 'http://192.168.1.192:8096'; OUT = '/opt/arm-station/a03cal'; import os; os.makedirs(OUT, exist_ok=True)
def post(p, d={}): return json.loads(urllib.request.urlopen(urllib.request.Request(X5 + p, json.dumps(d).encode(), {'Content-Type': 'application/json'}), timeout=5).read())['msg']
def st(): return json.loads(urllib.request.urlopen(X5 + '/api/state', timeout=5).read())
def wait(word, tmax=30):
    t0 = time.time()
    while time.time() - t0 < tmax:
        s = st()
        if not s['armed']: raise SystemExit('ABORT disarmed')
        if word in s['msg']: return s
        time.sleep(0.15)
    post('/api/stop'); raise SystemExit('ABORT timeout')
def tip(c, d, K, bg, pl):
    P = R.cloud(d, K); n, c0 = np.array(pl['n']), np.array(pl['c0']); h = (P - c0) @ n
    ch = (d > 0) & (bg > 0) & (bg - d > 40) & (h > 0.015) & (h < 0.75)
    ch = cv2.morphologyEx(ch.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    nl, lab, stt, _ = cv2.connectedComponentsWithStats(ch, 8)
    if nl < 2: return None
    big = 1 + int(np.argmax(stt[1:, 4]))
    if stt[big, 4] < 300: return None
    sel = lab == big; ys, xs = np.nonzero(sel); pts = P[sel]; hh = h[sel]
    base = np.array(pl['base']); r = pts - base; r = r - np.outer(r @ n, n); dist = np.linalg.norm(r, axis=1)
    far = dist >= np.sort(dist)[-max(15, len(dist) // 40)]          # farthest ~2.5% of the arm from its base = gripper tip
    return pts[far].mean(0), float(np.median(hh[far])), (int(xs[far].mean()), int(ys[far].mean())), int(stt[big, 4])
if sys.argv[1] == 'bg':
    c, d, K = R.grab(); n, c0, fr = R.fit_plane(R.cloud(d, K), d)
    P0 = R.cloud(d, K); hb = (P0 - c0) @ n; bm = (hb > 0.05) & (hb < 0.20) & (d > 0); nl, lab, stt, cen = cv2.connectedComponentsWithStats(bm.astype(np.uint8), 8)
    cand = [i for i in range(1, nl) if stt[i, 4] > 2000 and 150 < cen[i][0] < 500 and 150 < cen[i][1] < 400]; bi = max(cand, key=lambda i: stt[i, 4])
    bp = P0[lab == bi].mean(0); bp = bp - ((bp - c0) @ n) * n; print('arm base at px', cen[bi].round(), 'area', stt[bi, 4])
    np.save(OUT + '/bg.npy', d); json.dump({'n': n.tolist(), 'c0': c0.tolist(), 'base': bp.tolist()}, open(OUT + '/plane.json', 'w')); cv2.imwrite(OUT + '/bg.jpg', c); print('background saved, plane inliers', round(fr, 2))
elif sys.argv[1] == 'run':
    bg = np.load(OUT + '/bg.npy'); pl = json.load(open(OUT + '/plane.json')); names = sys.argv[2:]; rows = []
    for nm in names:
        print(post('/api/pose_go', {'name': nm})); wait('pose reached'); time.sleep(1.6)
        s = st(); c, d, K = R.grab(); r = tip(c, d, K, bg, pl)
        if r is None: print(nm, 'tip not found'); continue
        np.save('%s/%s_d.npy' % (OUT, nm), d.astype(np.uint16)); cv2.imwrite('%s/%s_raw.jpg' % (OUT, nm), c); x, hmin, px, area = r; cv2.circle(c, px, 5, (0, 0, 255), 2); cv2.imwrite('%s/%s.jpg' % (OUT, nm), c)
        rows.append({'name': nm, 'cam': x.tolist(), 'h': hmin, 'px': px, 'p_cmd': s['p_cmd'], 'q_cmd': s['q_cmd'], 'q_meas': s['q_meas'], 'p_meas': s['p_meas']})
        print(nm, 'tip px', px, 'height %.3f' % hmin, 'cmd', s['p_cmd'])
    print(post('/api/reset')); wait('reset done', 40)
    json.dump(rows, open(OUT + '/samples.json', 'w'), indent=1); print(len(rows), 'samples')
if sys.argv[1] in ('run', 'fit'):
    rows = json.load(open(OUT + '/samples.json')); C = np.array([r['cam'] for r in rows]); T = np.array([r['p_cmd'] for r in rows])
    A = np.linalg.lstsq(np.c_[C, np.ones(len(C))], T, rcond=None)[0]; e = np.linalg.norm(np.c_[C, np.ones(len(C))] @ A - T, axis=1) * 1000
    loo = []
    for i in range(len(C)):
        m = np.arange(len(C)) != i; Ai = np.linalg.lstsq(np.c_[C[m], np.ones(m.sum())], T[m], rcond=None)[0]; loo.append(np.linalg.norm(np.r_[C[i], 1] @ Ai - T[i]) * 1000)
    json.dump({'A': A.tolist(), 'n': len(C), 'fit_mm': float(e.mean()), 'loo_mm': float(np.mean(loo))}, open('/opt/arm-station/a03_cam_map.json', 'w'))
    print('fit error mean %.1f max %.1f mm; leave-one-out mean %.1f max %.1f mm' % (e.mean(), e.max(), np.mean(loo), np.max(loo)))
