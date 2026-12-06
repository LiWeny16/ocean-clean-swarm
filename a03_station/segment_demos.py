"""Segment and clean A03 teleop demos: for each demo find grasp / release, cut into phases, drop idle time,
and write demos_clean/<tag>.json + summary.json.  Usage: segment_demos.py"""
import json, glob, os, math
D = '/opt/moonfall/a03/demos'; O = '/opt/moonfall/a03/demos_clean'; os.makedirs(O, exist_ok=True)
rows = []
for fn in sorted(glob.glob(D + '/*.json')):
    d = json.load(open(fn)); F = d['frames']; tag = d['tag']
    if d.get('mode') != 'real' or len(F) < 40: continue
    ev = d.get('events', [])
    tg = next((e['t'] for e in ev if e['event'] == 'grasp'), None)
    tr = next((e['t'] for e in ev if e['event'] == 'release' and tg is not None and e['t'] > tg), None)
    row = {'tag': tag, 'label': d.get('label'), 'result': d.get('result'), 'dur_s': round(F[-1]['t'], 1), 'usable': False}
    if tg is None or tr is None:
        row['why'] = 'no grasp+release pair'; rows.append(row); continue
    near = lambda t: min(F, key=lambda f: abs(f['t'] - t))
    fg, fr = near(tg), near(tr)
    # approach starts at the last moment the tip was >= 20 cm above the grasp height before grasping
    hi = [f for f in F if f['t'] < tg and f['p_grasp'][2] >= fg['p_grasp'][2] + 0.20]
    t_app = hi[-1]['t'] if hi else F[0]['t']
    # drop idle frames (command not changing)
    def moving(seg):
        out = [seg[0]] if seg else []
        for f in seg[1:]:
            if math.dist(f['p_grasp'], out[-1]['p_grasp']) > 0.002 or f['grasp'] != out[-1]['grasp']: out.append(f)
        return out
    ph = {'approach': moving([f for f in F if t_app <= f['t'] <= tg]),
          'carry': moving([f for f in F if tg < f['t'] <= tr]),
          'retreat': moving([f for f in F if f['t'] > tr])}
    row.update(usable=True, grasp_t=tg, release_t=tr, approach_s=round(tg - t_app, 1), carry_s=round(tr - tg, 1),
               grasp_cmd_xyz=fg['p_grasp'], grasp_q_cmd=fg['q_cmd'], grasp_q_meas=fg['q_meas'],
               release_cmd_xyz=fr['p_grasp'], release_q_cmd=fr['q_cmd'], release_q_meas=fr['q_meas'],
               frames={k: len(v) for k, v in ph.items()})
    json.dump({'tag': tag, 'label': d.get('label'), 'result': d.get('result'), 'phases': ph, 'summary': row}, open('%s/%s.json' % (O, tag), 'w'))
    rows.append(row)
json.dump(rows, open(O + '/summary.json', 'w'), indent=1)
for r in rows:
    if r['usable']: print(r['tag'], r['label'], r['result'], 'total %.0fs approach %.0fs carry %.0fs' % (r['dur_s'], r['approach_s'], r['carry_s']), 'grasp xyz', [round(v, 3) for v in r['grasp_cmd_xyz']], 'drop xyz', [round(v, 3) for v in r['release_cmd_xyz']], r['frames'])
    else: print(r['tag'], r['label'], 'NOT USABLE:', r['why'], '%.0fs' % r['dur_s'])
