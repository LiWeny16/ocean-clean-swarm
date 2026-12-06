# A03 drop arm station (RDK X5)

Qingyu (Feagine) A03 continuum arm, rotating-gripper version, controlled from an RDK X5.

## What is here
- `a03_teleop.py` + `a03_teleop.html` — web remote on port 8096: joystick (horizontal plane) + lift bar, step buttons, gripper, one-key return to zero, demo recorder. Starts the vendor bringup itself in `sim` (serial off) or `real` mode.
- `a03_kin.py` — piecewise-constant-curvature kinematics; matches the vendor node to 0.00 mm on 15 random shapes (`fk_pairs.json`).
- `random_demo.py`, `sim_test.py`, `sim_run.sh`, `fk_pairs.py`, `fb_peek.py` — test and probe scripts.
- `udev/` — stable device names (`/dev/a03_arm`, `/dev/cam_a03_wrist`, `/dev/cam_x5_wide`) and the boot-time HTTP clock sync (the X5 has no RTC battery).
- `a03_rdk_bringup.md` — notes from the vendor manual.

## Setup on the X5
1. Vendor runtime: `qingyu-api-ros2-A03-rotating-gripper_0.0.9_arm64.deb` from the vendor manual (not in this repo).
2. Copy this folder to `/opt/moonfall/a03/`, then `./run_teleop.sh sim` and open `http://<x5>:8096`.

## Safety model
Starts disarmed; arming copies the measured shape so the first command equals the current pose; speed cap 6 cm/s; page silent for 1 s -> hold; STOP holds in place.

## Known problems (2026-12-06, first real-arm runs)
- Measured bend is about 70 % of the commanded bend; tip is 3-6 cm from the commanded point. Needs closed loop on the arm's shape feedback.
- The tip solver sometimes stalls on large moves (2 of 11 random targets in simulation).
- Shape feedback paused once for about 5 s; cause unknown.
- Joystick, reset and the 6 cm/s speed are tested in simulation only.
