# Read-only: subscribe to A03 feedback for a few seconds, print the latest sample of each feedback type.
import time, rclpy
from rclpy.node import Node
from qingyu_api.msg import QingyuCommand
rclpy.init(); n = Node('fb_peek'); last = {}; cnt = {}
def cb(m):
    last[m.cmd_mode] = m; cnt[m.cmd_mode] = cnt.get(m.cmd_mode, 0) + 1
n.create_subscription(QingyuCommand, '/qingyu_imu_feedback', cb, 50)
t0 = time.time()
while time.time() - t0 < 4: rclpy.spin_once(n, timeout_sec=0.1)
for k in sorted(last):
    m = last[k]
    f = {a: getattr(m, a) for a in m.get_fields_and_field_types() if a.startswith('fb') or a.startswith('feedback')}
    f = {a: (list(v) if hasattr(v, '__len__') and not isinstance(v, str) else v) for a, v in f.items()}
    f = {a: v for a, v in f.items() if v not in (0, 0.0, False, '', [0]*len(v) if isinstance(v, list) else None)}
    print(hex(k), cnt[k], f)
