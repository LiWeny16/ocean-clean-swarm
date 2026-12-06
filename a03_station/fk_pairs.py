# SIM ONLY (run with enable_serial:=false). Publishes random FK commands and records the vendor
# kinematics node's answer, to validate our own PCC forward kinematics.
import json, random, time, rclpy
from rclpy.node import Node
from qingyu_api.msg import QingyuCommand, KinematicState
rclpy.init(); n = Node('fk_pairs')
pub = n.create_publisher(QingyuCommand, '/qingyu_api', 10)
got = []
def cb(m): got.append(m)
n.create_subscription(KinematicState, '/qingyu_kinematic_state', cb, 50)
random.seed(1); out = []
cmds = [[0, 0, 0, 0, 0, 0]] + [[random.uniform(0, 60), random.uniform(-180, 180), random.uniform(0, 90),
         random.uniform(-180, 180), random.uniform(0, 90), random.uniform(-180, 180)] for _ in range(14)]
for c in cmds:
    m = QingyuCommand(); m.cmd_mode = 1; m.gripper_mode = 1
    m.theta1, m.phi1, m.theta2, m.phi2, m.theta3, m.phi3 = [float(v) for v in c]
    got.clear(); t0 = time.time()
    while time.time() - t0 < 1.0:
        pub.publish(m); rclpy.spin_once(n, timeout_sec=0.01)
    if got:
        s = got[-1]
        out.append({'cmd': c, 'state_cfg': [s.theta1, s.phi1, s.theta2, s.phi2, s.theta3, s.phi3],
                    'pose': [s.x, s.y, s.z, s.roll, s.pitch, s.yaw], 'valid': s.valid})
json.dump(out, open('/opt/moonfall/a03/fk_pairs.json', 'w'), indent=1)
print(len(out), 'pairs'); print(json.dumps(out[:3]))
