#!/bin/bash
# READ-ONLY inspection #16 (run on soc1, 10.0.1.41): what the navigation did with the goal sent 2026-12-14 12:21:40
# Bangkok = 13:21:40 robot time (CST): which task id it used, whether it planned, and why it failed.
# Creates nothing, changes nothing, restarts nothing.
exec 2>&1
sec(){ echo; echo "=================== $1"; }
LOGROOT=/agibot/data/log
CUR=$(ls -1d "$LOGROOT"/log_* 2>/dev/null | sort | tail -1)
P="$CUR/pnc/running_planning.log"
W='^\[2026-12-14 13:2[1-3]:'

sec "CLOCK / BOOT ($P)"
date; echo "booted: $(uptime -s)"; ls -la "$P"

sec "NAVIGATION SERVICE 13:21-13:23 (task id, start, result)"
grep -aE "$W" "$P" | grep -aE 'PncServiceModule' | grep -av 'onActionGetStateRequest' | head -40 | cut -c1-420

sec "PLANNER / BEHAVIOUR TREE ERRORS 13:21-13:23"
grep -aE "$W" "$P" | grep -aiE 'fail|error|no valid path|potential|reject|abort|collision|not locali' \
  | grep -avE 'mqtt|onActionGetStateRequest' | head -30 | cut -c1-420

sec "POSE THE NAVIGATION USED (first lines after the goal)"
grep -aE "$W" "$P" | grep -aE 'converting from base_link to map|Similar compare|failed to plan from' | head -8 | cut -c1-300

sec "ActionGetState MISMATCHES (last 3)"
grep -aE "$W" "$P" | grep -a 'onActionGetStateRequest' | tail -3 | cut -c1-300

sec DONE
