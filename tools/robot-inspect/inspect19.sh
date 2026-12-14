#!/bin/bash
# READ-ONLY inspection #19 (run on soc1, 10.0.1.41): why the navigation (vectorflux) cannot reach its MQTT broker
# ("Failed to connect mqtt broker: TCP/TLS connect failure", broker_addr tcp://${MQTT_BROKER_IP}:1883) while other
# modules can, and whether soc1 routes back through soc0 (so a PC on the robot's Wi-Fi could reach soc1 directly).
# Opens two short TCP test connections, nothing else. Creates nothing, changes nothing, restarts nothing.
exec 2>&1
sec(){ echo; echo "=================== $1"; }
LOGROOT=/agibot/data/log
CUR=$(ls -1d "$LOGROOT"/log_* 2>/dev/null | sort | tail -1)

sec "HOST"
hostname; date; echo "booted: $(uptime -s)"

sec "WHERE MQTT_BROKER_IP IS SET (scripts, env files)"
timeout 30 grep -rsn 'MQTT_BROKER_IP' /agibot/software/*/scripts /agibot/software/*/config /etc/environment /etc/profile.d 2>/dev/null \
  | grep -v '/tmp/' | head -20 | cut -c1-220

sec "BROKER ADDRESS PER MODULE CONFIG (broker_addr lines)"
timeout 30 grep -rsn 'broker_addr' /agibot/software/*/config 2>/dev/null | grep -v '/tmp/' | head -20 | cut -c1-220

sec "MQTT VARIABLES IN THE RUNNING NAVIGATION / MAP PROCESSES (readable only if same user)"
for name in vectorflux map_manager; do
  for pid in $(pgrep -f "$name" | head -2); do
    echo "-- $name pid $pid:"; tr '\0' '\n' < /proc/$pid/environ 2>/dev/null | grep -iE 'mqtt|broker' | cut -c1-120
  done
done

sec "CAN SOC1 REACH A BROKER"
for a in 10.0.1.40 127.0.0.1; do
  if timeout 3 bash -c "</dev/tcp/$a/1883" 2>/dev/null; then echo "$a:1883 reachable"; else echo "$a:1883 NOT reachable"; fi
done

sec "NAVIGATION'S FIRST MQTT LINES THIS BOOT"
grep -a -m4 -iE 'mqtt.*(connect|broker)|broker' "$CUR/pnc/running_planning.log" 2>/dev/null | cut -c1-240

sec "ROUTES ON SOC1 (does traffic for 192.168.88.x go back via soc0?)"
ip route 2>/dev/null

sec DONE
