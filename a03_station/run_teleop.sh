#!/bin/bash
# Start the A03 teleop server (it starts the vendor bringup itself). Usage: run_teleop.sh [sim|real]
export ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77
source /opt/ros/humble/setup.bash; source /opt/qinyu_mechanical_arm_api/install/setup.bash
cd /opt/moonfall/a03
exec python3 /opt/moonfall/a03/a03_teleop.py "${1:-sim}"
