#!/bin/bash
# READ-ONLY inspection #12 (run on soc1, 10.0.1.41): why a navigation goal (PlanningNaviToPose2D) was not taken -
# the navigation (pnc / vectorflux) log lines about goals, localization and errors of this boot, and what the robot's
# task master says about localization. Creates nothing, changes nothing, restarts nothing.
exec 2>&1
sec(){ echo; echo "=================== $1"; }
LOGROOT=/agibot/data/log
CUR=$(ls -1d "$LOGROOT"/log_* 2>/dev/null | sort | tail -1)

sec "CLOCK / BOOT ($CUR)"
date; echo "booted: $(uptime -s)"

sec "LOG FILES THAT MENTION NAVIGATION GOALS"
FILES=$(timeout 60 grep -rlaE --include='*.log' 'NaviToPose|PlanningNavi|navi_to_pose|NavigateToPose' "$CUR" 2>/dev/null | head -8)
echo "${FILES:-(none)}"

for f in $FILES; do
  sec "GOAL LINES: $f"
  grep -naE 'NaviToPose|PlanningNavi|navi_to_pose|NavigateToPose|goal|reject|refuse|not locali|locali[sz]ation|relocali|fail|error|timeout' "$f" \
    | grep -av 'GetCurrentWorkingMap' | tail -40 | cut -c1-320
done

sec "LOCALIZATION / RELOCALIZATION RESULTS (all logs of this boot, last 30)"
timeout 60 grep -rhaiE --include='*.log' 'relocali[sz]ation (result|success|succeed|fail)|reloc.*(success|fail)|loc_map_id|localization (state|status)|is_localized|lost' "$CUR" 2>/dev/null \
  | tail -30 | cut -c1-320

sec DONE
