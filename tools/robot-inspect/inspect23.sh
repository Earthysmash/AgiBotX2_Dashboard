#!/bin/bash
# READ-ONLY stage 23: every software version this board reports. It only reads version files and log lines - it
# changes nothing, starts nothing, and does not read the license file itself.
sec() { echo; echo "=================== $1"; }

sec "BOARD"
hostname
grep -E '^(PRETTY_NAME|VERSION_ID)=' /etc/os-release 2>/dev/null
echo "kernel $(uname -r)"
date

sec "VERSION FILES under /agibot/software (all of them)"
find /agibot/software -maxdepth 3 -type f \( -name '.version' -o -name 'version' -o -name 'version.json' \
     -o -name '.hds_generate_version' -o -iname '*version*.txt' \) 2>/dev/null | sort | while read -r f; do
  echo "----- $f"
  head -c 300 "$f" | tr -d '\r'
  echo
done

LOG=$(ls -1d /agibot/data/log/log_* 2>/dev/null | sort | tail -1)
sec "RUNNING BUILDS: 'App Version Info' of every module in this boot's logs ($LOG)"
grep -rhoa -m 2 'App Version Info: .*' "$LOG" 2>/dev/null | sed 's/^App Version Info: //' | sort -u

sec "LICENSE: header lines the modules log (the license file is NOT read)"
grep -rhoa -m 20 -E '(License Type|License UUID|License Source|License File|Official Issued At|Bundled Issued At|Expires? At|Valid Until|Temporary Load Warning): .*' "$LOG" 2>/dev/null | sort -u | head -20

sec DONE
