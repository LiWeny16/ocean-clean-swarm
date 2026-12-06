export ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=77
source /opt/ros/humble/setup.bash; source /opt/qinyu_mechanical_arm_api/install/setup.bash
cd /opt/moonfall
timeout 50 ros2 launch qingyu_api qingyu_api_bringup.launch.py serial_device:=/dev/a03_arm enable_serial:=false enable_gui:=false use_rviz:=false > sim_launch.log 2>&1 &
sleep 8
if ! grep -q "串口发送已关闭" sim_launch.log; then echo "ABORT: serial not confirmed off"; kill %1; exit 1; fi
python3 /opt/moonfall/a03/$1
kill %1 2>/dev/null; wait
