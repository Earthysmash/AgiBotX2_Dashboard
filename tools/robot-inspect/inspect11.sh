#!/bin/bash
# READ-ONLY inspection #11 (run on soc1, 10.0.1.41): why the map service (map_manager, HTTP port 50000) keeps
# stopping / restarting. Reads uptime, ports, process start times, the map_manager logs of this boot, the execution
# manager's lines about it, and kernel messages about crashes. Creates nothing, changes nothing, restarts nothing.
exec 2>&1
sec(){ echo; echo "=================== $1"; }
LOGROOT=/agibot/data/log
CUR=$(ls -1d "$LOGROOT"/log_* 2>/dev/null | sort | tail -1)

sec "CLOCK / UPTIME"
date; echo "booted: $(uptime -s)"; uptime

sec "IS ANYTHING LISTENING ON 50000 (map service)?"
ss -ltn | grep -E ':(50000|50001|53176)\b' || echo "(nothing on 50000/50001/53176)"

sec "MAP / SLAM / NAV PROCESSES (start time = last (re)start)"
ps -eo pid,user,lstart,etime,args --no-headers \
  | grep -E 'map_manager|/slam|vectorflux|auto_integrated|perception|em-server' \
  | grep -v -e grep -e base64 | cut -c1-230

sec "MAP_MANAGER LOG FILES THIS BOOT ($CUR)"
ls -la --time-style=+%H:%M:%S "$CUR"/map_manager/ 2>/dev/null | tail -20

sec "MAP_MANAGER: last errors / warnings (newest log)"
F=$(ls -1t "$CUR"/map_manager/*.log 2>/dev/null | grep -v fastdds | head -1)
echo "file: $F"
grep -aiE 'error|fatal|abort|segment|core dump|exception|exit|shutdown|license|signal' "$F" 2>/dev/null | tail -25 | cut -c1-400

sec "MAP_MANAGER: last 25 lines"
tail -25 "$F" 2>/dev/null | cut -c1-400

sec "EXECUTION MANAGER about map_manager (restarts / exits)"
for f in $(ls -1 "$CUR"/em*/*.log "$CUR"/em/*.log 2>/dev/null | head -5); do
  echo "----- $f"; grep -aiE 'map_manager' "$f" | tail -20 | cut -c1-300
done

sec "KERNEL: crashes / out-of-memory (if readable)"
dmesg 2>/dev/null | grep -iE 'segfault|oom|killed process|map_manager' | tail -15 || echo "(dmesg not readable)"
free -m

sec DONE
