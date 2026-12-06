"""Blind pick-and-drop by replaying a cleaned demo through the teleop server API.
Usage: auto_pick.py <demo_tag> [--execute]   (without --execute: print the plan only)"""
import json, sys, time, random, os, urllib.request
sys.path.insert(0, '/opt/moonfall/a03'); from a03_kin import fk_grasp
B = 'http://127.0.0.1:8096'; POSES = '/opt/moonfall/a03/poses.json'
def post(p, d={}): return json.loads(urllib.request.urlopen(urllib.request.Request(B + p, json.dumps(d).encode(), {'Content-Type': 'application/json'}), timeout=5).read())['msg']
def st(): return json.loads(urllib.request.urlopen(B + '/api/state', timeout=5).read())
tag = sys.argv[1]; go = '--execute' in sys.argv
d = json.load(open('/opt/moonfall/a03/demos_clean/%s.json' % tag)); A = d['phases']['approach']; S = d['summary']
idx = sorted(set([round(i * (len(A) - 1) / 5) for i in range(6)])); way = [A[i]['q_cmd'] for i in idx]
P = json.load(open(POSES))
for k, q in enumerate(way): P['auto_%d' % k] = q
C = '/opt/moonfall/a03/demos_clean/'
P['drop_right'] = json.load(open(C + '20261206_211047.json'))['summary']['release_q_cmd']
P['drop_left'] = json.load(open(C + '20261206_213517.json'))['summary']['release_q_cmd']
side = next((a.split('=')[1] for a in sys.argv if a.startswith('--drop=')), random.choice(['left', 'right']))
P['auto_drop'] = P['drop_' + side]; json.dump(P, open(POSES, 'w'), indent=1)
print('plan from', tag)
for k, q in enumerate(way): print('  approach %d tip xyz' % k, [round(float(v), 3) for v in fk_grasp(q)[0]])
print('  grasp at', [round(v, 3) for v in S['grasp_cmd_xyz']], ' drop', side, 'at', [round(float(v), 3) for v in fk_grasp(P['auto_drop'])[0]])
if not go: sys.exit(0)
def wait(done_words, tmax=25):
    t0 = time.time()
    while time.time() - t0 < tmax:
        s = st()
        if not s['armed']: raise SystemExit('ABORT: disarmed')
        if any(w in s['msg'] for w in done_words): return s
        time.sleep(0.15)
    post('/api/stop'); raise SystemExit('ABORT: timeout, holding')
log = {'tag': tag, 't': time.time(), 'drop': side}
SH = '/opt/moonfall/a03/auto_shots'; os.makedirs(SH, exist_ok=True)
def shot(name):
    for cam, url in (('rs', 'http://192.168.1.117:8099/raw.jpg'), ('wide', 'http://127.0.0.1:8899/snap/cam2'), ('wrist', 'http://127.0.0.1:8899/snap/cam1')):
        try: open('%s/%d_%s_%s.jpg' % (SH, int(log['t']), name, cam), 'wb').write(urllib.request.urlopen(url, timeout=4).read())
        except Exception as e: print('shot', cam, 'failed', e)
shot('before')
post('/api/grasp', {'on': False})
for k in range(len(way)): print(post('/api/pose_go', {'name': 'auto_%d' % k})); wait(['pose reached'])
time.sleep(0.8); post('/api/grasp', {'on': True}); time.sleep(2.0)
log['obj_after_close'] = st().get('obj'); shot('grasp')
print(post('/api/pose_go', {'name': 'auto_0'})); wait(['pose reached']); time.sleep(0.5)
print(post('/api/reset')); wait(['reset done'], 30)
s = st(); log['obj_at_zero'] = s.get('obj'); shot('held'); print('holding something (arm sensor):', s.get('obj'))
print(post('/api/pose_go', {'name': 'auto_drop'})); wait(['pose reached']); time.sleep(0.8)
post('/api/grasp', {'on': False}); time.sleep(1.5)
print(post('/api/reset')); wait(['reset done'], 30)
shot('after'); log['dur_s'] = round(time.time() - log['t'], 1); print('done in', log['dur_s'], 's', log)
open('/opt/moonfall/a03/auto_log.jsonl', 'a').write(json.dumps(log) + '\n')
