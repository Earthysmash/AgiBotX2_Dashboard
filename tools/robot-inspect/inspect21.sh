#!/bin/bash
# READ-ONLY inspection #21 (run on soc1, 10.0.1.41): where the X2's robot model is (URDF / xacro / MJCF + meshes),
# so it can be copied to the PC for the console's 3D joint view. Creates nothing, changes nothing.
exec 2>&1
sec(){ echo; echo "=================== $1"; }

sec "HOST"
hostname; date

sec "MODEL FILES under /agibot (urdf, xacro, mjcf xml)"
timeout 120 find /agibot -maxdepth 9 \( -iname '*.urdf' -o -iname '*.xacro' -o -iname '*.mjcf' -o \( -iname '*.xml' -ipath '*mjcf*' \) \) \
  2>/dev/null | grep -viE '/test|/tmp/' | head -40

sec "PER URDF: size, links, joints, mesh folder"
for f in $(timeout 120 find /agibot -maxdepth 9 -iname '*.urdf' 2>/dev/null | grep -viE '/test|/tmp/' | head -12); do
  echo "----- $f ($(stat -c %s "$f") bytes)"
  echo "links: $(grep -c '<link ' "$f")  joints: $(grep -c '<joint ' "$f")  revolute: $(grep -c 'type="revolute"' "$f")"
  grep -o '<joint name="[^"]*"' "$f" | head -6 | tr '\n' ' '; echo
  grep -o 'filename="[^"]*"' "$f" | sed 's/filename=//' | sort -u | head -4
  grep -o 'filename="[^"]*"' "$f" | sed 's/filename=//;s/"//g' | xargs -r -n1 dirname | sort | uniq -c | head -4
done

sec "MESH FOLDERS (stl / dae / obj) near the models"
timeout 60 find /agibot -maxdepth 9 -type d -iname 'meshes' 2>/dev/null | head -10 | while read d; do
  echo "$d : $(ls "$d" 2>/dev/null | wc -l) files, $(du -sh "$d" 2>/dev/null | cut -f1)"
done

sec DONE
