#!/usr/bin/env python3
"""A03 web teleop + demo recorder (RDK X5).  http://<x5>:8096/

Safety model
- Starts DISARMED: publishes nothing to the arm.
- Arming copies the measured posture into the command, so the first command equals where the arm is.
- 100 Hz loop moves the command toward a Cartesian target with speed caps (3 cm/s, 20 deg/s axis, 30 deg/s joint).
- Page heartbeat: if the page is silent for 1 s the target snaps to the current command (arm holds still).
- STOP button: target = current command (hold). DISARM: stop publishing.
- Bringup is started by this server: mode "sim" (serial off) or "real" (serial on). Default sim.
"""
import json, math, os, signal, subprocess, sys, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import numpy as np
import rclpy
from rclpy.node import Node
from qingyu_api.msg import QingyuCommand, KinematicState

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from a03_kin import fk_grasp, q_to_u, u_to_q  # noqa: E402

PORT = 8096
HZ = 100.0
DT = 1.0 / HZ
V_MAX = 0.06            # m/s grasp-centre speed
W_MAX = math.radians(20)  # rad/s tool-axis turn rate
DU_MAX = 60.0 * DT      # deg per tick per bend component
TH_LIM = [55.0, 120.0, 120.0]   # margins under the vendor limits 60/135/135
R_MAX, Z_MIN, Z_MAX = 0.50, 0.06, 0.78
HEARTBEAT_S = 1.0
CAMWALL = 'http://127.0.0.1:8899'
DEMO_DIR = '/opt/moonfall/a03/demos'
POSES = '/opt/moonfall/a03/poses.json'
BRINGUP_LOG = '/opt/moonfall/a03/bringup.log'


class Arm:
    def __init__(self, node):
        self.node = node
        self.lock = threading.Lock()
        self.pub = node.create_publisher(QingyuCommand, '/qingyu_api', 10)
        node.create_subscription(QingyuCommand, '/qingyu_imu_feedback', self.on_fb, 50)
        node.create_subscription(KinematicState, '/qingyu_kinematic_state', self.on_ks, 10)
        self.mode = 'off'          # off | sim | real
        self.proc = None
        self.armed = False; self.ori_on = False
        self.q_meas = None; self.t_meas = 0.0; self.grip_meas = None; self.obj = None
        self.q_cmd = None; self.u_cmd = None
        self.p_tgt = None; self.a_tgt = None
        self.grasp = False; self.grip_angle = 0.0
        self.last_seen = 0.0
        self.ks = None
        self.msg = 'ready'
        self.rec = None
        self.seq = 0
        self.resetting = False
        self.vel = np.zeros(3); self.vel_t = 0.0
        self.u_goal = None
        self.v_max = V_MAX
        self.meas_goal = None; self.tip_err = None

    # ---- feedback
    def on_fb(self, m):
        if m.cmd_mode != 0x38:
            return
        with self.lock:
            self.q_meas = np.array([m.fb1_theta, m.fb1_phi, m.fb2_theta, m.fb2_phi, m.fb3_theta, m.fb3_phi], float)
            self.t_meas = time.time(); self.grip_meas = m.feedback_gripper_angle
            self.obj = bool(m.feedback_gripper_object_state)

    def on_ks(self, m):
        self.ks = m

    # ---- bringup
    def bringup(self, mode):
        with self.lock:
            if self.armed:
                return 'disarm first'
        self.stop_bringup()
        if mode not in ('sim', 'real'):
            self.mode = 'off'; return 'stopped'
        args = ['ros2', 'launch', 'qingyu_api', 'qingyu_api_bringup.launch.py', 'serial_device:=/dev/a03_arm',
                'enable_gui:=false', 'use_rviz:=false', 'enable_serial:=' + ('true' if mode == 'real' else 'false')]
        self.proc = subprocess.Popen(args, stdout=open(BRINGUP_LOG, 'w'), stderr=subprocess.STDOUT,
                                     start_new_session=True)
        self.mode = mode
        with self.lock:
            self.q_meas = None
        return 'bringup ' + mode

    def stop_bringup(self):
        if self.proc and self.proc.poll() is None:
            os.killpg(self.proc.pid, signal.SIGINT)
            try:
                self.proc.wait(8)
            except subprocess.TimeoutExpired:
                os.killpg(self.proc.pid, signal.SIGKILL)
        self.proc = None

    # ---- arming
    def arm(self):
        with self.lock:
            if self.mode == 'off':
                return 'start bringup first'
            if self.mode == 'real':
                if self.q_meas is None or time.time() - self.t_meas > 0.5:
                    return 'no fresh feedback from the arm'
                q0 = self.q_meas.copy()
            else:
                q0 = self.q_meas.copy() if self.q_meas is not None else np.zeros(6)
            self.q_cmd = q0; self.u_cmd = q_to_u(q0)
            p, R = fk_grasp(q0)
            self.p_tgt = p.copy(); self.a_tgt = R[:, 2].copy()
            if self.grip_meas is not None:
                self.grip_angle = float(self.grip_meas)
            self.armed = True; self.ori_on = False; self.last_seen = time.time()
            return 'armed at measured posture'

    def disarm(self):
        with self.lock:
            self.armed = False
        return 'disarmed (no longer publishing)'

    def set_vel(self, vx, vy, vz):
        v = np.clip(np.array([vx, vy, vz], float), -1, 1)
        with self.lock:
            if not self.armed:
                return 'not armed'
            if np.any(v):
                self.resetting = False
            self.vel = v; self.vel_t = time.time()
        return 'joystick'

    def reset(self):
        with self.lock:
            if not self.armed:
                return 'not armed'
            self.u_goal = None; self.resetting = True
        return 'resetting: straightening slowly (STOP cancels)'

    def pose_go(self, name):
        try:
            q = json.load(open(POSES))[name]
        except Exception:
            return 'no saved pose %s' % name
        with self.lock:
            if not self.armed:
                return 'not armed'
            self.u_goal = q_to_u(np.array(q, float)); self.resetting = True
        return 'going to %s (STOP cancels)' % name

    def pose_save(self, name):
        with self.lock:
            if self.q_cmd is None:
                return 'not armed'
            q = [round(float(v), 3) for v in self.q_cmd]
        try:
            d = json.load(open(POSES))
        except Exception:
            d = {}
        d[name] = q; json.dump(d, open(POSES, 'w'), indent=1)
        return 'saved pose %s' % name

    def goto_meas(self, x, y, z, k=None):
        # closed loop on the arm's own shape feedback: drive the MEASURED tip to (x, y, z)
        with self.lock:
            if not self.armed:
                return 'not armed'
            if self.mode == 'real' and (self.q_meas is None or time.time() - self.t_meas > 0.5):
                return 'no fresh feedback from the arm'
            self.resetting = False; self.meas_goal = np.array([x, y, z], float); self.last_seen = time.time(); self.k_meas = float(k) if k else 0.7
        return 'tip servo'

    def hold(self):
        self.meas_goal = None
        with self.lock:
            self.resetting = False; self.vel = np.zeros(3)
            if self.q_cmd is not None:
                p, R = fk_grasp(self.q_cmd)
                self.p_tgt = p; self.a_tgt = R[:, 2].copy()
        return 'hold'

    # ---- commands from page
    def jog(self, dx=0, dy=0, dz=0):
        with self.lock:
            if not self.armed:
                return 'not armed'
            self.resetting = False; self.meas_goal = None
            p = self.p_tgt + np.array([dx, dy, dz], float)
            r = math.hypot(p[0], p[1])
            if r > R_MAX:
                p[:2] *= R_MAX / r
            p[2] = min(max(p[2], Z_MIN), Z_MAX)
            self.p_tgt = p
        return 'target %.3f %.3f %.3f' % tuple(p)

    def tilt(self, ax, ay):
        """Turn the target tool axis by small angles (rad) about world x / y."""
        with self.lock:
            if not self.armed:
                return 'not armed'
            a = self.a_tgt
            for axis, ang in ((np.array([1.0, 0, 0]), ax), (np.array([0, 1.0, 0]), ay)):
                if ang:
                    a = a * math.cos(ang) + np.cross(axis, a) * math.sin(ang) + axis * np.dot(axis, a) * (1 - math.cos(ang))
            self.a_tgt = a / np.linalg.norm(a); self.ori_on = True
        return 'axis %.2f %.2f %.2f' % tuple(self.a_tgt)

    def free_ori(self):
        with self.lock:
            self.ori_on = False
        return 'orientation free (tip position only)'

    def goto(self, x, y, z):
        with self.lock:
            if not self.armed:
                return 'not armed'
            self.p_tgt = np.array([x, y, z], float)
        return self.jog(0, 0, 0)

    def point_down(self):
        with self.lock:
            if not self.armed:
                return 'not armed'
            self.a_tgt = np.array([0, 0, -1.0]); self.ori_on = True
        return 'gripper axis target: down'

    # ---- control loop
    def step(self):
        with self.lock:
            if not self.armed:
                return
            if time.time() - self.last_seen > HEARTBEAT_S:
                p, R = fk_grasp(self.q_cmd); self.p_tgt = p; self.a_tgt = R[:, 2].copy(); self.resetting = False
            if self.resetting:
                # one-key reset: straighten every section along a straight line in bend space, 15 deg/s max
                goal = np.zeros(6) if self.u_goal is None else self.u_goal
                dv = goal - self.u_cmd; n = float(np.abs(dv).max())
                sm = (15.0 if self.u_goal is None else 25.0) * DT
                self.u_cmd = goal.copy() if n <= sm else self.u_cmd + dv * (sm / n)
                if self.u_goal is None:
                    self.grip_angle -= max(-0.5 * DT, min(0.5 * DT, self.grip_angle))
                self.q_cmd = u_to_q(self.u_cmd, self.q_cmd)
                p, R = fk_grasp(self.q_cmd); self.p_tgt = p; self.a_tgt = R[:, 2].copy(); self.ori_on = False
                if self.u_goal is None and np.abs(self.u_cmd).max() < 1e-3 and abs(self.grip_angle) < 1e-3:
                    self.resetting = False; self.msg = 'reset done: arm straight up'
                elif self.u_goal is not None and n <= sm:
                    self.resetting = False; self.u_goal = None; self.msg = 'pose reached'
            if time.time() - self.vel_t < 0.3 and not self.resetting and np.any(self.vel):
                # joystick: slide the target, but never let it run more than 4 cm ahead of the command
                pc = fk_grasp(self.q_cmd)[0]
                pn = self.p_tgt + self.vel * self.v_max * DT
                r = math.hypot(pn[0], pn[1])
                if r > R_MAX:
                    pn[:2] *= R_MAX / r
                pn[2] = min(max(pn[2], Z_MIN), Z_MAX)
                if np.linalg.norm(pn - pc) < 0.04:
                    self.p_tgt = pn
            if self.resetting:
                self.meas_goal = None
            if self.meas_goal is not None and (self.mode == 'sim' or (self.q_meas is not None and time.time() - self.t_meas < 0.3)):
                pm = fk_grasp(self.q_meas)[0] if self.mode == 'real' else fk_grasp(self.q_cmd)[0]
                e = self.meas_goal - pm; ne = float(np.linalg.norm(e)); self.tip_err = ne
                stp = getattr(self, 'k_meas', 0.7) * e * DT; ns = float(np.linalg.norm(stp))
                if ns > self.v_max * DT:
                    stp *= self.v_max * DT / ns
                pn = self.p_tgt + stp; pc = fk_grasp(self.q_cmd)[0]
                r = math.hypot(pn[0], pn[1])
                if r > 0.60:
                    pn[:2] *= 0.60 / r
                pn[2] = min(max(pn[2], 0.0), Z_MAX)
                if np.linalg.norm(pn - pc) < 0.05:      # do not wind up when the command cannot follow
                    self.p_tgt = pn
                self.msg = 'tip servo err %.0f mm' % (ne * 1000)
            u = self.u_cmd; q = self.q_cmd
            p, R = fk_grasp(q); a = R[:, 2]
            ep = self.p_tgt - p
            n = np.linalg.norm(ep)
            if n > self.v_max * DT:
                ep *= self.v_max * DT / n
            if np.dot(a, self.a_tgt) < -0.9:
                # target axis nearly opposite: cross product vanishes, so turn through a sideways axis first
                side = np.array([p[0], p[1], 0.0])
                side = side / np.linalg.norm(side) if np.linalg.norm(side) > 1e-3 else np.array([1.0, 0, 0])
                ea = np.cross(a, side)
            else:
                ea = np.cross(a, self.a_tgt)
            s = np.linalg.norm(ea)
            if s > W_MAX * DT:
                ea *= W_MAX * DT / s
            wo = 0.15 if self.ori_on else 0.0
            err = np.concatenate([ep, wo * ea])
            if np.linalg.norm(err) > 1e-7:
                J = np.zeros((6, 6)); h = 0.05
                for i in range(6):
                    du = np.zeros(6); du[i] = h
                    p2, R2 = fk_grasp(u_to_q(u + du, q))
                    J[:3, i] = (p2 - p) / h
                    J[3:, i] = wo * np.cross(a, R2[:, 2]) / h
                lam = 1e-7  # J is in m/deg (~0.007 per deg), so damping must be tiny
                th = np.array([math.hypot(u[2 * k], u[2 * k + 1]) / TH_LIM[k] for k in range(3)])
                wj = np.repeat(1.0 / (1.0 + 30.0 * th ** 6), 2)
                Jw = J * wj
                du = wj * (Jw.T @ np.linalg.solve(Jw @ Jw.T + lam * np.eye(6), err))
                # secondary goal in the null space: drift bends back toward straight (away from limits)
                Jp = np.linalg.pinv(J[:3] if not self.ori_on else J, rcond=1e-3)
                Jn = J[:3] if not self.ori_on else J
                du = du + (np.eye(6) - Jp @ Jn) @ (-0.004 * u)
                du = np.clip(du, -DU_MAX, DU_MAX)
                u = u + du
                for k in range(3):
                    th = math.hypot(u[2 * k], u[2 * k + 1])
                    if th > TH_LIM[k]:
                        u[2 * k:2 * k + 2] *= TH_LIM[k] / th
                self.u_cmd = u; self.q_cmd = u_to_q(u, q)
            q = self.q_cmd
            m = QingyuCommand(); m.cmd_mode = 0x01; m.gripper_mode = 0x01
            self.seq = (self.seq + 1) & 0xFFFFFFFF or 1
            m.control_sequence = self.seq
            m.theta1, m.phi1, m.theta2, m.phi2, m.theta3, m.phi3 = [float(v) for v in q]
            m.enable = bool(self.grasp)
            m.gripper_angle = float(max(-math.pi / 2, min(math.pi / 2, self.grip_angle)))
            if self.mode == 'sim':
                self.q_meas = q.copy(); self.t_meas = time.time()
            rec = self.rec
        self.pub.publish(m)
        if rec is not None and time.time() - rec['t_last'] >= 0.05:
            rec['t_last'] = time.time()
            pg, Rg = fk_grasp(q)
            rec['frames'].append({'t': round(time.time() - rec['t0'], 3), 'q_cmd': [round(v, 3) for v in q],
                                  'q_meas': None if self.q_meas is None else [round(v, 3) for v in self.q_meas],
                                  'p_grasp': [round(v, 4) for v in pg], 'axis': [round(v, 4) for v in Rg[:, 2]],
                                  'grasp': bool(m.enable), 'grip_angle': round(m.gripper_angle, 4)})

    def loop(self):
        nxt = time.monotonic()
        while True:
            try:
                self.step()
            except Exception as e:  # keep the loop alive, but stop moving
                self.msg = 'control error: %s' % e
                self.hold()
            nxt += DT
            time.sleep(max(0.0, nxt - time.monotonic()))

    # ---- recording
    def snap(self, tag):
        out = {}
        for cam in ('cam1', 'cam2'):
            try:
                data = urllib.request.urlopen(CAMWALL + '/snap/' + cam, timeout=3).read()
                fn = '%s_%s.jpg' % (tag, cam)
                open(os.path.join(DEMO_DIR, fn), 'wb').write(data); out[cam] = fn
            except Exception as e:
                out[cam] = 'err %s' % e
        return out

    def rec_start(self, label):
        os.makedirs(DEMO_DIR, exist_ok=True)
        tag = time.strftime('%Y%m%d_%H%M%S')
        rec = {'tag': tag, 'label': label, 'mode': self.mode, 't0': time.time(), 't_last': 0, 'frames': [],
               'events': [], 'snaps': {}}
        rec['snaps']['before'] = self.snap(tag + '_before')
        self.rec = rec
        return 'recording ' + tag

    def rec_event(self, name):
        rec = self.rec
        if rec is not None:
            rec['events'].append({'t': round(time.time() - rec['t0'], 3), 'event': name,
                                  'snaps': self.snap('%s_%s_%d' % (rec['tag'], name, len(rec['events'])))})

    def rec_stop(self, result):
        rec = self.rec; self.rec = None
        if rec is None:
            return 'not recording'
        rec['snaps']['after'] = self.snap(rec['tag'] + '_after')
        rec['result'] = result; rec.pop('t_last', None)
        fn = os.path.join(DEMO_DIR, rec['tag'] + '.json')
        json.dump(rec, open(fn, 'w'))
        return 'saved %s (%d frames, %s)' % (os.path.basename(fn), len(rec['frames']), result)

    def state(self):
        with self.lock:
            self.last_seen = time.time()
            d = {'mode': self.mode, 'armed': self.armed, 'grasp': self.grasp, 'grip_angle': self.grip_angle,
                 'msg': self.msg, 'v_max': self.v_max, 'tip_err': self.tip_err if self.meas_goal is not None else None, 'recording': None if self.rec is None else self.rec['tag'],
                 'fb_age': None if self.q_meas is None else round(time.time() - self.t_meas, 2),
                 'obj': self.obj}
            if self.q_meas is not None:
                d['q_meas'] = [round(v, 1) for v in self.q_meas]
                d['p_meas'] = [round(v, 3) for v in fk_grasp(self.q_meas)[0]]
            if self.q_cmd is not None and self.armed:
                p, R = fk_grasp(self.q_cmd)
                d['q_cmd'] = [round(v, 1) for v in self.q_cmd]
                d['p_cmd'] = [round(v, 3) for v in p]; d['axis'] = [round(v, 2) for v in R[:, 2]]
                d['p_tgt'] = [round(v, 3) for v in self.p_tgt]
                d['track_err_mm'] = round(float(np.linalg.norm(self.p_tgt - p)) * 1000, 1)
                d['ori_on'] = self.ori_on
            n = len(self.rec['frames']) if self.rec else 0
            d['rec_frames'] = n
        try:
            d['demos'] = sorted(f for f in os.listdir(DEMO_DIR) if f.endswith('.json'))[-8:]
        except FileNotFoundError:
            d['demos'] = []
        return d


ARM = None


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype='application/json'):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code); self.send_header('Content-Type', ctype)
        self.send_header('Cache-Control', 'no-store'); self.send_header('Content-Length', str(len(b)))
        self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        if self.path in ('/', '/index.html'):
            return self.send(200, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'a03_teleop.html'),
                                       'rb').read(), 'text/html; charset=utf-8')
        if self.path == '/qr.svg':
            fn = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'qr.svg')
            if os.path.exists(fn):
                return self.send(200, open(fn, 'rb').read(), 'image/svg+xml')
        if self.path == '/api/state':
            return self.send(200, json.dumps(ARM.state()))
        if self.path.startswith('/demos/'):
            fn = os.path.join(DEMO_DIR, os.path.basename(self.path))
            if os.path.exists(fn):
                return self.send(200, open(fn, 'rb').read(), 'image/jpeg' if fn.endswith('.jpg') else 'application/json')
        self.send(404, '{}')

    def do_POST(self):
        n = int(self.headers.get('Content-Length', 0) or 0)
        try:
            a = json.loads(self.rfile.read(n) or b'{}')
        except Exception:
            a = {}
        p = self.path; r = 'unknown'
        if p == '/api/bringup': r = ARM.bringup(a.get('mode', 'sim'))
        elif p == '/api/arm': r = ARM.arm()
        elif p == '/api/disarm': r = ARM.disarm()
        elif p == '/api/stop': r = ARM.hold()
        elif p == '/api/reset': r = ARM.reset()
        elif p == '/api/speed':
            ARM.v_max = max(0.02, min(0.15, float(a.get('v', V_MAX)))); r = 'speed %.0f cm/s' % (ARM.v_max * 100)
        elif p == '/api/pose_go': r = ARM.pose_go(str(a.get('name')))
        elif p == '/api/pose_save': r = ARM.pose_save(str(a.get('name')))
        elif p == '/api/vel': r = ARM.set_vel(a.get('vx', 0), a.get('vy', 0), a.get('vz', 0))
        elif p == '/api/jog': r = ARM.jog(a.get('dx', 0), a.get('dy', 0), a.get('dz', 0))
        elif p == '/api/tilt': r = ARM.tilt(a.get('ax', 0), a.get('ay', 0))
        elif p == '/api/down': r = ARM.point_down()
        elif p == '/api/free': r = ARM.free_ori()
        elif p == '/api/goto': r = ARM.goto(a.get('x'), a.get('y'), a.get('z'))
        elif p == '/api/goto_meas': r = ARM.goto_meas(a.get('x'), a.get('y'), a.get('z'), a.get('k'))
        elif p == '/api/grasp':
            ARM.grasp = bool(a.get('on')); ARM.rec_event('grasp' if ARM.grasp else 'release'); r = 'grasp %s' % ARM.grasp
        elif p == '/api/rotate':
            ARM.grip_angle = max(-math.pi / 2, min(math.pi / 2, ARM.grip_angle + float(a.get('d', 0))))
            r = 'gripper rotation %.0f deg' % math.degrees(ARM.grip_angle)
        elif p == '/api/rec_start': r = ARM.rec_start(a.get('label', ''))
        elif p == '/api/note': ARM.rec_event(str(a.get('name', 'note'))); r = 'marked'
        elif p == '/api/rec_stop': r = ARM.rec_stop(a.get('result', ''))
        ARM.msg = r
        self.send(200, json.dumps({'msg': r}))


def main():
    global ARM
    rclpy.init()
    node = Node('a03_teleop')
    ARM = Arm(node)
    threading.Thread(target=rclpy.spin, args=(node,), daemon=True).start()
    threading.Thread(target=ARM.loop, daemon=True).start()
    ARM.bringup(sys.argv[1] if len(sys.argv) > 1 else 'sim')

    def bye(*_):
        ARM.disarm(); ARM.stop_bringup(); os._exit(0)
    signal.signal(signal.SIGTERM, bye); signal.signal(signal.SIGINT, bye)
    ThreadingHTTPServer(('0.0.0.0', PORT), H).serve_forever()


if __name__ == '__main__':
    main()
