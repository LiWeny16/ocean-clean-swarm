"""A03 piecewise-constant-curvature kinematics (validated against the vendor's qingyu_pcc_kinematics_node).
Config q = [theta1, phi1, theta2, phi2, theta3, phi3] in degrees (theta = bend, phi = bend direction).
Vendor pose = pcc tip relative to the PCC base (straight arm -> z = 0.48), RPY deg, R = Rz*Ry*Rx.
World (table) frame used by our tools: base of the arm housing; PCC base is BASE_Z above it;
grasp centre is GRASP_OFF along the tip z axis."""
import numpy as np
L = 0.16; BASE_Z = 0.1675; GRASP_OFF = 0.14

def Rz(a): c, s = np.cos(a), np.sin(a); return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.0]])
def Ry(a): c, s = np.cos(a), np.sin(a); return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])

def seg(th, ph):
    th, ph = np.radians(th), np.radians(90.0 - ph)  # vendor phi convention (fitted, 0.00 mm on 15 samples)
    if abs(th) < 1e-9: p = np.array([0, 0, L])
    else: p = (L / th) * np.array([(1 - np.cos(th)) * np.cos(ph), (1 - np.cos(th)) * np.sin(ph), np.sin(th)])
    return Rz(ph) @ Ry(th) @ Rz(-ph), p

def fk_tip(q):
    R = np.eye(3); p = np.zeros(3)
    for i in range(3):
        Ri, pi = seg(q[2 * i], q[2 * i + 1]); p = p + R @ pi; R = R @ Ri
    return p, R

def fk_grasp(q):
    """Grasp centre in the world frame (z from the bottom of the arm housing)."""
    p, R = fk_tip(q)
    return p + np.array([0, 0, BASE_Z]) + R @ np.array([0, 0, GRASP_OFF]), R

def rpy(R):
    return np.degrees([np.arctan2(R[2, 1], R[2, 2]), np.arcsin(-np.clip(R[2, 0], -1, 1)), np.arctan2(R[1, 0], R[0, 0])])

# Bend-vector parametrisation u_i = theta_i*(cos phi_i, sin phi_i): smooth through the straight pose.
def q_to_u(q): return np.array([q[0] * np.cos(np.radians(q[1])), q[0] * np.sin(np.radians(q[1])),
                                q[2] * np.cos(np.radians(q[3])), q[2] * np.sin(np.radians(q[3])),
                                q[4] * np.cos(np.radians(q[5])), q[4] * np.sin(np.radians(q[5]))])
def u_to_q(u, q_prev=None):
    q = []
    for i in range(3):
        a, b = u[2 * i], u[2 * i + 1]; th = float(np.hypot(a, b))
        ph = float(np.degrees(np.arctan2(b, a))) if th > 1e-6 else (q_prev[2 * i + 1] if q_prev is not None else 0.0)
        q += [th, ph]
    return np.array(q)
