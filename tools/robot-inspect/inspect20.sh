#!/bin/bash
# READ-ONLY inspection #20 (run on soc1, 10.0.1.41): how the robot's own cobridge is started (script, port, ROS
# environment with AgiBot's aimdk_msgs), what app manager starts it, and which ports listen now.
# Creates nothing, changes nothing, starts nothing.
exec 2>&1
sec(){ echo; echo "=================== $1"; }

sec "HOST"
hostname; date; echo "booted: $(uptime -s)"

sec "COBRIDGE FILES"
ls -la /agibot/software/cobridge 2>/dev/null | head -30
for f in $(ls /agibot/software/cobridge/*.sh /agibot/software/cobridge/*/*.sh 2>/dev/null | head -6); do
  echo "----- $f"; grep -vE '^\s*#|^\s*$' "$f" | head -60 | cut -c1-200
done
for f in $(ls /agibot/software/cobridge/*.yaml /agibot/software/cobridge/*/*.yaml /agibot/software/cobridge/*/*.xml 2>/dev/null | head -4); do
  echo "----- $f"; grep -vE '^\s*#|^\s*$' "$f" | head -40 | cut -c1-200
done

sec "WHO STARTS COBRIDGE (app manager / scripts / units that mention it)"
timeout 40 grep -rlsE 'cobridge' /agibot/software/*/config /agibot/software/*/scripts /agibot/software/em* /etc/systemd 2>/dev/null | head -12
which aima 2>/dev/null && timeout 10 aima em --help 2>&1 | head -30

sec "aimdk_msgs ON SOC1 (host)"
timeout 60 find /agibot -maxdepth 7 -type d -name aimdk_msgs 2>/dev/null | head -6

sec "LISTENING TCP PORTS NOW"
ss -ltn 2>/dev/null | awk 'NR>1 {print $4}' | sort -u | head -60 | tr '\n' ' '; echo

sec "RUNNING BRIDGE-LIKE PROCESSES"
ps -eo pid,user,lstart,args --no-headers | grep -iE 'cobridge|foxglove|rosbridge|websocket' | grep -v grep | cut -c1-250

sec DONE
