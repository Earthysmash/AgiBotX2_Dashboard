#!/bin/bash
# READ-ONLY inspection #13 (run on soc1, 10.0.1.41): what the robot did with start_relocalization / relocalization_pose
# (and the HTTP global relocalization) in the last hour: SLAM, auto_integrated and map_manager log lines about
# relocalization, localization start/stop and errors. Creates nothing, changes nothing, restarts nothing.
exec 2>&1
sec(){ echo; echo "=================== $1"; }
LOGROOT=/agibot/data/log
CUR=$(ls -1d "$LOGROOT"/log_* 2>/dev/null | sort | tail -1)

sec "CLOCK / BOOT ($CUR)"
date; echo "booted: $(uptime -s)"

sec "PROCESSES (start time)"
ps -eo pid,lstart,args --no-headers | grep -E 'map_manager|/slam|auto_integrated|vectorflux' | grep -v -e grep -e base64 | cut -c1-200

for mod in slam auto_integrated map_manager; do
  for f in $(ls -1t "$CUR"/$mod/*.log 2>/dev/null | grep -v fastdds | head -2); do
    sec "$mod: relocalization / localization lines (last 60) - $f"
    grep -aiE 'relocali|reloc_|relocalization_pose|integrated_command|start_reloc|initial ?pose|init_pose|localization (start|stop|fail|succ)|loc(alization)? (state|status)|lost|fail|error' "$f" \
      | grep -avE 'GetCurrentWorkingMap|GetRegionAddMap|FillMapAndRegionData' | tail -60 | cut -c1-320
  done
done

sec DONE
