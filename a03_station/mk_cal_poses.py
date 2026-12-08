"""Pick calibration poses over the tray from the cleaned demos (poses the user already drove through). Writes cal_* into poses.json."""
import json, glob, sys
sys.path.insert(0, '/opt/moonfall/a03'); from a03_kin import fk_grasp
PF = '/opt/moonfall/a03/poses.json'; P = {k: v for k, v in json.load(open(PF)).items() if not k.startswith('cal_')}
seq = []
for fn in sorted(glob.glob('/opt/moonfall/a03/demos_clean/2*.json')):
    A = json.load(open(fn))['phases']['approach']
    if len(A) < 8: continue
    pick = [A[0], A[len(A) // 3], A[2 * len(A) // 3], A[-1]]
    for f in pick:
        z = f['p_grasp'][2]
        if 0.07 <= z <= 0.36: seq.append(f['q_cmd'])
    seq.append(A[0]['q_cmd'])          # climb back up before the next column
names = []
for i, q in enumerate(seq): P['cal_%02d' % i] = q; names.append('cal_%02d' % i)
json.dump(P, open(PF, 'w'), indent=1)
for n in names: print(n, [round(float(v), 3) for v in fk_grasp(P[n])[0]])
