#!/bin/bash
# READ-ONLY inspection #15 (run on soc1, 10.0.1.41): what the navigation (vectorflux PncServiceModule) did with the goal
# of 20:19:27 robot time after it started it, whether it answers PlanningNaviToPose2D over HTTP, and where its MQTT
# broker is set. Prints no passwords. Creates nothing, changes nothing, restarts nothing.
exec 2>&1
sec(){ echo; echo "=================== $1"; }
LOGROOT=/agibot/data/log
CUR=$(ls -1d "$LOGROOT"/log_* 2>/dev/null | sort | tail -1)
P="$CUR/pnc/running_planning.log"

sec "CLOCK ($P)"
date; ls -la "$P"

sec "PncServiceModule 20:19:27-20:21:59 (full lines)"
grep -aE '^\[2026-12-09 20:(19:2[7-9]|19:[3-5][0-9]|2[01]:[0-5][0-9])' "$P" | grep -a 'PncServiceModule' \
  | grep -av 'onActionGetStateRequest' | head -80 | cut -c1-900

sec "TASK RESULT LINES 20:19:27-20:24:59 (status, fail, cancel, arrive, stop)"
grep -aE '^\[2026-12-09 20:(19:[2-5][0-9]|2[0-4]:[0-5][0-9])' "$P" \
  | grep -aiE 'task_status|task state|succe|fail|abort|cancel|arriv|reach|stuck|no (valid )?path|collision|emergency|stop|timeout' \
  | grep -avE 'mqtt broker|onActionGetStateRequest' | head -60 | cut -c1-500

sec "CONTROL OUTPUT SAMPLE 20:19:27-20:19:45 (velocity / controller / locomotion)"
grep -aE '^\[2026-12-09 20:19:(2[7-9]|3[0-9]|4[0-5])' "$P" | grep -aiE 'cmd_vel|velocity|mppi|controller|locomotion|twist|motion' \
  | head -25 | cut -c1-400

sec "ActionGetState error (full text, last 2)"
grep -a 'onActionGetStateRequest' "$P" | tail -2 | cut -c1-700

sec "MQTT BROKER SETTINGS OF THE NAVIGATION (config, read-only, no passwords)"
grep -rnsiE 'broker|mqtt' /agibot/software/nav/config/vectorflux/ 2>/dev/null \
  | grep -viE 'pass|secret|token|key' | grep -v '^\s*#' | head -20 | cut -c1-300

sec DONE
