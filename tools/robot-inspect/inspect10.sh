#!/bin/bash
# READ-ONLY inspection #10 (run on soc1, 10.0.1.41): the map manager's license error in full, since which boot it
# happens, whether other modules report license problems, license file names/dates (contents are NOT read),
# and the software version files. Creates nothing, changes nothing, starts/stops nothing, publishes nothing.
exec 2>&1
sec(){ echo; echo "=================== $1"; }
LOGROOT=/agibot/data/log

sec "CLOCK"
date; echo "booted: $(uptime -s)"

CUR=$(ls -1d "$LOGROOT"/log_* 2>/dev/null | sort | tail -1)
sec "CURRENT BOOT ($CUR): map_manager license error with the lines around it"
timeout 30 grep -a -B8 -A3 'license denied' "$CUR"/map_manager/*.log 2>/dev/null | cut -c1-1500 | head -60

sec "CURRENT BOOT: every distinct license line of map_manager (full length)"
timeout 30 grep -ahi 'licen' "$CUR"/map_manager/*.log 2>/dev/null | sed -E 's/^\[[^]]*\]//' | sort -u | cut -c1-2000 | head -20

sec "CURRENT BOOT: license lines of the other modules (first 3 per file)"
for f in $(timeout 60 grep -ril 'licen' "$CUR" 2>/dev/null | grep -v '/map_manager/' | head -30); do
  echo "----- $f"; grep -aih 'licen' "$f" | head -3 | cut -c1-600
done

sec "HISTORY: map manager per boot (oldest first, last 40 boots)"
for d in $(ls -1d "$LOGROOT"/log_* 2>/dev/null | sort | tail -40); do
  if ! ls "$d"/map_manager/*.log >/dev/null 2>&1; then echo "$(basename "$d"): no map_manager log"; continue; fi
  den=$(cat "$d"/map_manager/*.log 2>/dev/null | grep -ac 'license denied')
  r404=$(cat "$d"/map_manager/*.log 2>/dev/null | grep -ac 'get 404')
  first=$(cat "$d"/map_manager/*.log 2>/dev/null | grep -a '\[MapManagerModule\]' | grep -av 'license' | head -1 | cut -c1-220)
  echo "$(basename "$d"): license_denied=$den http_404=$r404 | first MapManagerModule line: ${first:-none}"
done

sec "LICENSE FILES (names, sizes, dates only - contents NOT read)"
timeout 90 find /agibot /etc -xdev \( -path "$LOGROOT" -o -path /agibot/data/var \) -prune -o \
  -iname '*licen*' ! -name 'LICENSE*' ! -name 'LICENCE*' ! -name 'license.txt' ! -name 'COPYING*' -print 2>/dev/null \
  | grep -vE 'site-packages|dist-packages|/share/doc|/node_modules/' | head -40 \
  | while read -r p; do ls -ld --time-style=full-iso "$p"; done

sec "SOFTWARE VERSION FILES (first 400 bytes each)"
for f in $(find /agibot/software -maxdepth 2 -type f -iname '*version*' 2>/dev/null | head -8); do
  echo "----- $f"; head -c 400 "$f"; echo
done

sec DONE
