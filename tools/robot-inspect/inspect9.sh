#!/bin/bash
# READ-ONLY inspection #9 (run on soc1, 10.0.1.41): why the map / localization HTTP services answer 404,
# and which system mode the robot is in (/aima/sm/system_state: Business vs. Develop_* modes).
# Reads uptime, ports, processes, ONE message of two state topics and recent log lines.
# Creates nothing, changes nothing, starts/stops nothing, publishes nothing, calls no services.
exec 2>&1
sec(){ echo; echo "=================== $1"; }

sec HOST
hostname; echo "booted: $(uptime -s)"; uptime

sec "LISTENING TCP PORTS"
ss -ltn | head -60

sec "MAP / SLAM / NAV / PERCEPTION PROCESSES (start time)"
ps -eo pid,user,lstart,args --no-headers \
  | grep -E 'map_manager|slam|vectorflux|auto_integrated|perception|app_proxy|task_master|aimrt|em-server' \
  | grep -v -e grep -e base64 | cut -c1-260 | head -50

source /opt/ros/humble/setup.bash >/dev/null 2>&1
AIMA_ENV=/agibot/data/home/agi/.aima/env/bashrc
[ -r "$AIMA_ENV" ] && source "$AIMA_ENV" >/dev/null 2>&1
echo; echo "ros env: ROS_DISTRO=$ROS_DISTRO aima_env=$([ -r "$AIMA_ENV" ] && echo yes || echo missing)"

# message type given explicitly: no graph lookup, no ros2 daemon is started
sec "SYSTEM STATE (one message of /aima/sm/system_state)"
OUT=$(timeout 15 ros2 topic echo --once /aima/sm/system_state aimdk_msgs/msg/SmSystemState 2>&1)
[ -n "$OUT" ] && echo "$OUT" | head -60 || echo "(no message within 15 s)"

sec "MODULE STATES (one message of /aima/sm/monitor_info)"
OUT=$(timeout 15 ros2 topic echo --once /aima/sm/monitor_info aimdk_msgs/msg/SmSystemNode 2>&1)
[ -n "$OUT" ] && echo "$OUT" | head -200 || echo "(no message within 15 s)"

sec "RECENT NAV LOG FILES (changed in the last 4 h, newest first)"
LOGS=$(timeout 60 find /agibot/data /agibot/software/nav /var/log -type f \( -name '*.log' -o -name '*.log.*' -o -name '*.txt' \) -mmin -240 \
  \( -ipath '*map_manager*' -o -ipath '*mapping*' -o -ipath '*slam*' -o -ipath '*perception*' -o -ipath '*app_proxy*' -o -ipath '*task_master*' -o -ipath '*nav*' \) \
  -printf '%T@ %p\n' 2>/dev/null | sort -rn | head -12 | cut -d' ' -f2-)
[ -z "$LOGS" ] && echo "(none found or not readable)"
echo "$LOGS"
for f in $(echo "$LOGS" | head -5); do
  echo; echo "----- $f : last errors/warnings"
  grep -aiE 'error|fatal|fail|exception|abort|not found|timeout' "$f" | tail -12 | cut -c1-260
  echo "----- $f : last lines"
  tail -8 "$f" | cut -c1-260
done

sec DONE
