#!/bin/bash
# READ-ONLY inspection #18 (run on soc0, 10.0.1.40): what a bridge needs to call the robot's speech / gesture / emoji
# ROS 2 services (where aimdk_msgs is installed), whether the robot runs its own cobridge (command, port, environment),
# the exact service definitions, and which topic carries the voice assistant's recognized text.
# ros2 CLI runs with --no-daemon (starts no background daemon). Creates nothing, changes nothing, restarts nothing.
exec 2>&1
sec(){ echo; echo "=================== $1"; }

sec "HOST"
hostname; date; echo "booted: $(uptime -s)"

sec "aimdk_msgs INSTALLS (and the setup files next to them)"
DIRS=$(timeout 90 find / -xdev -maxdepth 8 -type d -name aimdk_msgs -path '*share*' 2>/dev/null | head -6)
echo "${DIRS:-(none found)}"
for d in $DIRS; do
  p=$(dirname "$(dirname "$d")"); echo "-- prefix $p"; ls "$p"/setup.bash "$p"/local_setup.bash 2>/dev/null
done

sec "BRIDGE PROCESSES (cobridge / foxglove / rosbridge): pid, user, start, command"
ps -eo pid,user,lstart,args --no-headers | grep -iE 'cobridge|foxglove|rosbridge' | grep -v grep | cut -c1-300
echo "-- listening ports 8765 / 21274 / 9090"
ss -ltn 2>/dev/null | grep -E ':(8765|21274|9090)\b'

sec "BRIDGE ENVIRONMENT (ROS paths only; readable only for our own processes)"
for pid in $(pgrep -f 'cobridge|foxglove' | head -3); do
  echo "pid $pid:"; tr '\0' '\n' < /proc/$pid/environ 2>/dev/null | grep -E '^(AMENT_PREFIX_PATH|ROS_DISTRO|ROS_DOMAIN_ID|RMW_IMPLEMENTATION)=' | cut -c1-500
done

sec "COBRIDGE: install and who starts it (read-only listing)"
ls -la /agibot/software/cobridge 2>/dev/null | head -15
timeout 30 grep -rlsE 'cobridge' /agibot/software/*/config /agibot/software/*/scripts 2>/dev/null | head -10

sec "ROS 2 TOPICS about agent / speech / faces (with types)"
source /opt/ros/humble/setup.bash 2>/dev/null
FIRST=$(echo "$DIRS" | head -1)
[ -n "$FIRST" ] && P=$(dirname "$(dirname "$FIRST")") && [ -f "$P/local_setup.bash" ] && source "$P/local_setup.bash"
timeout 40 ros2 topic list -t --no-daemon 2>/dev/null \
  | grep -iE 'agent|interaction|asr|speech|voice|wake|nlu|intent|text|face|person|human|tts' | head -40

sec "SERVICE DEFINITIONS"
for t in aimdk_msgs/srv/PlayTts aimdk_msgs/srv/SetMcPresetMotion aimdk_msgs/srv/PlayEmoji; do
  echo "--- $t"; timeout 20 ros2 interface show "$t" 2>/dev/null | grep -vE '^\s*#|^\s*$' | head -70
done

sec "WHAT /interaction_agent/interaction_agent IS"
timeout 30 ros2 topic info /interaction_agent/interaction_agent -v --no-daemon 2>/dev/null | head -25

sec DONE
