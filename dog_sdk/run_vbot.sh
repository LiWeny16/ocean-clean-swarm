#!/usr/bin/env bash
set -e
source /opt/vita/ros/humble/setup.bash
source /opt/vita/aorta/ros/local_setup.bash
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export ROS_DOMAIN_ID=178
export ROS_LOCALHOST_ONLY=1
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec /usr/bin/flock --nonblock --no-fork "${HOME}/.ocean-vbot.lock" \
  /usr/bin/python3 -u "${SCRIPT_DIR}/vbot_worker.py" "$@"
