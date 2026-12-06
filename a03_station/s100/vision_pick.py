"""A03 look-then-pick. RealSense finds the tallest thing in the tray, the arm servoes its own measured tip onto it,
closes, lifts, drops left/right. Usage: vision_pick.py [--execute] [--drop=left|right] [--n=1]"""
import json, sys, time, random, os, urllib.request, numpy as np, cv2
sys.path.insert(0, '/opt/arm-station'); import rs_detect as R
X5 = 'http://192.168.1.192:8096'; M = json.load(open('/opt/arm-station/a03_cam_rigid.json')); Rm, tv = np.array(M['R']), np.array(M['t'])
LOG = '/opt/arm-station/a03pick'; os.makedirs(LOG, exist_ok=True)
def post(p, d={}): return json.loads(urllib.request.urlopen(urllib.request.Request(X5 + p, json.dumps(d).encode(), {'Content-Type': 'application/json'}), timeout=5).read())['msg']
def st(): return json.loads(urllib.request.urlopen(X5 + '/api/state', timeout=5).read())
def wait(word, tmax=40):
    t0 = time.time()
    while time.time() - t0 < tmax:
        s = st()
        if not s['armed']: raise SystemExit('ABORT disarmed')
        if word in s['msg']: return s
        time.sleep(0.15)
    post('/api/stop'); raise SystemExit('ABORT timeout')
BASE0 = np.array(json.load(open('/opt/arm-station/a03cal/plane.json'))['base'])
def base_now():
    c, d, K = R.grab(); P0 = R.cloud(d, K); n, c0, _ = R.fit_plane(P0, d); hb = (P0 - c0) @ n; bm = (hb > 0.05) & (hb < 0.20) & (d > 0)
    nl, lab, stt, cen = cv2.connectedComponentsWithStats(bm.astype(np.uint8), 8)
    cand = [i for i in range(1, nl) if stt[i, 4] > 2000 and 150 < cen[i][0] < 500 and 150 < cen[i][1] < 400]; bi = max(cand, key=lambda i: stt[i, 4])
    bp = P0[lab == bi].mean(0); return bp - ((bp - c0) @ n) * n
def targets():
    shift = base_now() - BASE0; print('camera shift since calibration (mm)', (shift * 1000).round())
    if np.linalg.norm(shift) > 0.08: raise SystemExit('camera moved too much, recalibrate')
    c, h, out, pl = R.detect(hmin=0.022, hmax=0.12, amin=40); T = []
    for o in out:
        p = Rm @ (np.array(o['cam']) - shift) + tv
        if 0.28 <= p[1] <= 0.62 and abs(p[0]) <= 0.22: o['arm'] = p; o['reach'] = float(np.hypot(p[0], p[1])); T.append(o)
    return c, sorted(T, key=lambda o: (o['reach'] > 0.50, -o['area']))
def servo(tgt, tol, tmax):
    t0 = time.time(); ok = 0; ne = 9.0; it = 0
    while time.time() - t0 < tmax:
        m = post('/api/goto_meas', {'x': float(tgt[0]), 'y': float(tgt[1]), 'z': float(tgt[2])})
        if 'tip servo' not in m: time.sleep(0.3); continue
        time.sleep(0.3); s = st(); it += 1
        if not s['armed']: raise SystemExit('ABORT disarmed')
        ne = float(np.linalg.norm(np.array(tgt) - np.array(s['p_meas']))); ok = ok + 1 if ne < tol else 0
        if it % 6 == 0: print('   err mm %.0f' % (ne * 1000), 'cmd', np.round(s['p_cmd'], 3), 'meas', np.round(s['p_meas'], 3))
        if ok >= 2: break
    post('/api/stop'); return ne
go = '--execute' in sys.argv; n = int(next((a.split('=')[1] for a in sys.argv if a.startswith('--n=')), 1))
for k in range(n):
    side = next((a.split('=')[1] for a in sys.argv if a.startswith('--drop=')), random.choice(['left', 'right']))
    c, T = targets(); n_before = len(T); tag = time.strftime('%H%M%S')
    if not T: print('nothing found in the tray'); break
    o = T[0]; p = o['arm'].copy(); r = np.array([p[0], p[1], 0.0]); r /= np.linalg.norm(r)
    tgt = p + 0.03 * r; tgt[2] = max(p[2] - 0.02, p[2] - o['h'] + 0.025); above = tgt + np.array([0, 0, 0.10])
    for t in T: cv2.circle(c, tuple(t['px']), 4, (0, 255, 255), 1)
    cv2.circle(c, tuple(o['px']), 9, (0, 0, 255), 2); cv2.imwrite('%s/%s_target.jpg' % (LOG, tag), c); cv2.imwrite('/tmp/pick_target.jpg', c)
    print('found', len(T), 'things; target px', o['px'], 'height %.3f' % o['h'], 'arm xyz', p.round(3), '-> tip goal', tgt.round(3), 'drop', side)
    if not go: break
    log = {'tag': tag, 'target': tgt.tolist(), 'px': o['px'], 'drop': side}; v0 = st().get('v_max', 0.06); post('/api/speed', {'v': 0.08}); post('/api/grasp', {'on': False}); post('/api/free')
    log['err_above'] = servo(above, 0.03, 20); print('above err %.3f' % log['err_above'])
    log['err_goal'] = servo(tgt, 0.012, 25); print('goal err %.3f' % log['err_goal']); time.sleep(0.5)
    s = st(); log['p_meas'] = s['p_meas']; post('/api/grasp', {'on': True}); time.sleep(1.8); log['obj'] = st().get('obj')
    cc, _, _ = R.grab(); cv2.imwrite('%s/%s_grasp.jpg' % (LOG, tag), cc)
    servo(above + np.array([0, 0, 0.05]), 0.04, 10); log['obj_lift'] = st().get('obj'); print(post('/api/reset')); wait('reset done'); time.sleep(1.0)
    cc, _, _ = R.grab(); cv2.imwrite('%s/%s_held.jpg' % (LOG, tag), cc); c2, T2 = targets()
    log['still_there'] = any(np.linalg.norm(t['arm'][:2] - p[:2]) < 0.03 for t in T2); log['obj_at_zero'] = st().get('obj')
    log['got'] = bool(log['obj_lift'] or log['obj_at_zero'])
    if log['got']:
        for dx in (0.09, -0.18, 0.18, -0.18, 0.09): post('/api/jog', {'dx': dx}); time.sleep(0.9)      # happy wiggle at the top
        print(post('/api/pose_go', {'name': 'drop_' + side})); wait('pose reached'); time.sleep(0.8); post('/api/grasp', {'on': False}); time.sleep(1.5)
        print(post('/api/reset')); wait('reset done')
    else:
        print('nothing in the gripper: skip the drop, try again'); post('/api/grasp', {'on': False}); time.sleep(1.0)
    post('/api/speed', {'v': v0})
    print('RESULT', json.dumps(log)); open(LOG + '/log.jsonl', 'a').write(json.dumps(log) + '\n')
