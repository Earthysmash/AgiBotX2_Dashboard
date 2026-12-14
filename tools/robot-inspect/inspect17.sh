#!/bin/bash
# READ-ONLY inspection #17 (run on soc0, 10.0.1.40): can speech (PlayTts), preset gestures (SetMcPresetMotion, e.g. bow
# 3001) and face emoji (PlayEmoji) be reached without ROS 2 - i.e. are they registered with AimRT's http/mqtt backends,
# and what does cloud_proxy (HTTP :51057) forward? Also: is there any topic/channel with the voice assistant's recognized
# text or wake-up events? Creates nothing, changes nothing, restarts nothing.
exec 2>&1
sec(){ echo; echo "=================== $1"; }
LOGROOT=/agibot/data/log
CUR=$(ls -1d "$LOGROOT"/log_* 2>/dev/null | sort | tail -1)

sec "CLOCK / HOST ($CUR)"
date; hostname; echo "booted: $(uptime -s)"

sec "RPC TABLE ROWS: speech, gestures, emoji, agent (all module logs of this boot, unique)"
timeout 90 grep -rhaE --include='*.log' 'pb:/aimdk\.protocol\.[A-Za-z]*/(PlayTts|GetTtsDuration|StopTts[A-Za-z]*|SetTtsParameters|SetMcPresetMotion|GetMcPresetMotionState|SetMcAction|GetMcAction|PlayEmoji[A-Za-z]*|PlayDefaultEmoji|SetAgentProperties[A-Za-z]*|GetAgentProperties[A-Za-z]*|[A-Za-z]*Asr[A-Za-z]*|[A-Za-z]*Wake[A-Za-z]*)' "$CUR" 2>/dev/null \
  | sed 's/^\[[^]]*\]//' | tr -s ' ' | sort -u | head -60 | cut -c1-220

sec "CLOUD_PROXY: what it serves over HTTP / forwards (config + log, read-only)"
for d in /agibot/software/*/config; do grep -rlsiE 'cloud_proxy|51057' "$d" 2>/dev/null; done | head -10
CP=$(ls -1d "$CUR"/*cloud_proxy* 2>/dev/null | head -1)
echo "log dir: ${CP:-(none)}"
[ -n "$CP" ] && grep -rhaE 'Register http handle|func_name|RegisterServiceFunc|listen|port' "$CP" 2>/dev/null | sed 's/^\[[^]]*\]//' | sort -u | head -30 | cut -c1-220

sec "TOPICS/CHANNELS ABOUT RECOGNIZED SPEECH OR WAKE-UP (names only)"
timeout 90 grep -rhoaE --include='*.log' '/(agent|interaction|asr|voice|wakeup|speech)[A-Za-z0-9_/]*' "$CUR" 2>/dev/null | sort | uniq -c | sort -rn | head -40

sec DONE
