"""Random tip-motion demo through the teleop server. Usage: random_demo.py <amplitude_m> <n_moves> [seed]
Targets are random points within +-amplitude of the armed start position (z never above start, never below 0.25 m)."""
import json, random, sys, time, urllib.request
B = 'http://127.0.0.1:8096'
def post(p, d={}):
    return json.loads(urllib.request.urlopen(urllib.request.Request(B + p, json.dumps(d).encode(), {'Content-Type': 'application/json'})).read())['msg']
def st(): return json.loads(urllib.request.urlopen(B + '/api/state').read())
amp = float(sys.argv[1]); n = int(sys.argv[2]); random.seed(int(sys.argv[3]) if len(sys.argv) > 3 else 0)
s = st()
if not s['armed']: print(post('/api/arm')); time.sleep(0.5); s = st()
x0, y0, z0 = s['p_cmd']; print('start', s['p_cmd'])
res = []
for i in range(n + 1):
    if i < n: x, y, z = x0 + random.uniform(-amp, amp), y0 + random.uniform(-amp, amp), max(0.25, z0 - 0.06 - random.uniform(0, 2 * amp))
    else: x, y, z = x0, y0, z0 - 0.06  # return near start (straight-up is singular)
    post('/api/goto', {'x': x, 'y': y, 'z': z}); t0 = time.time()
    while time.time() - t0 < 25:
        s = st(); time.sleep(0.2)
        if s['track_err_mm'] < 3 and time.time() - t0 > 1: break
    res.append((i, round(time.time() - t0, 1), s['track_err_mm'], s['p_cmd'], s['p_meas'] if s.get('p_meas') else None))
    print('move %d  %.1fs  err %.1f mm  cmd %s  meas %s' % res[-1])
print(post('/api/stop'))
