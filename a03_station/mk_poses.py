import json, glob, math
d = json.load(open('/opt/moonfall/a03/demos/20261206_211047.json')); F = d['frames']
tg = [e['t'] for e in d['events'] if e['event'] == 'grasp'][0]; tr = [e['t'] for e in d['events'] if e['event'] == 'release'][0]
fg = min(F, key=lambda f: abs(f['t'] - tg)); fr = min(F, key=lambda f: abs(f['t'] - tr))
gx, gy = fg['p_grasp'][:2]
pre = [f for f in F if f['t'] < tg and f['p_grasp'][2] > 0.28]
fa = min(pre, key=lambda f: math.hypot(f['p_grasp'][0] - gx, f['p_grasp'][1] - gy) + 0.02 * (tg - f['t']) / 60)
P = {'tray_above': fa['q_cmd'], 'grasp_net1': fg['q_cmd'], 'drop': fr['q_cmd']}
json.dump(P, open('/opt/moonfall/a03/poses.json', 'w'), indent=1)
for k, f in (('tray_above', fa), ('grasp_net1', fg), ('drop', fr)): print(k, 't=%.1f' % f['t'], 'cmd xyz', f['p_grasp'], 'q_cmd', [round(v) for v in f['q_cmd']], 'q_meas', [round(v) for v in f['q_meas']])
d['label'] = 'net'; d['events'] = [e for i, e in enumerate(d['events']) if not (e['event'] == 'grasp' and i > 0 and d['events'][i-1]['event'] == 'grasp')]
d['marks'] = {'grasp_t': tg, 'release_t': tr, 'tray_above_t': fa['t']}
json.dump(d, open('/opt/moonfall/a03/demos/20261206_211047.json', 'w'))
