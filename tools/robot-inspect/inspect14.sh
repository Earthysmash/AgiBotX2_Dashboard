#!/bin/bash
# READ-ONLY inspection #14 (run on soc1, 10.0.1.41): why the navigation goal at 20:19:27 robot time (19:19:27 Bangkok)
# timed out, who serves PncService on :53176, and what the navigation needs about localization.
# Creates nothing, changes nothing, restarts nothing.
exec 2>&1
sec(){ echo; echo "=================== $1"; }
LOGROOT=/agibot/data/log
CUR=$(ls -1d "$LOGROOT"/log_* 2>/dev/null | sort | tail -1)

sec "CLOCK / BOOT ($CUR)"
date; echo "booted: $(uptime -s)"

sec "WHO LISTENS ON 53176 (PncService) AND 50000"
ss -ltnp 2>/dev/null | grep -E ':(53176|50000)\b' || ss -ltn | grep -E ':(53176|50000)\b'

sec "PncService IN THE RPC TABLES (which module serves it)"
timeout 60 grep -rhaE --include='*.log' 'PncService/PlanningNaviToPose2D|PncService/ActionGetState' "$CUR" 2>/dev/null | sort -u | head -12 | cut -c1-240

FILES=$(timeout 60 grep -rlaE --include='*.log' 'NaviToPose|PlanningNavi' "$CUR" 2>/dev/null | head -6)
sec "LOG FILES THAT MENTION NAVIGATION GOALS"
echo "${FILES:-(none)}"

for f in $FILES; do
  sec "AROUND THE GOAL (20:19:20-20:19:59): $f"
  grep -aE '^\[2026-12-09 20:19:(2[0-9]|3[0-9]|4[0-9]|5[0-9])' "$f" | grep -av 'GetCurrentWorkingMap' | head -60 | cut -c1-320
  sec "GOAL / LOCALIZATION LINES (last 30): $f"
  grep -aiE 'NaviToPose|PlanningNavi|reject|refuse|not locali|locali[sz]ed|loc_map|wait|timeout|fail|error' "$f" \
    | grep -av 'GetCurrentWorkingMap' | tail -30 | cut -c1-320
done

sec DONE
