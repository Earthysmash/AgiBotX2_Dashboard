# D1 Edu live camera detection

Run detection on a Windows PC using the robot camera through an SSH tunnel.
The robot camera service must already be running. The PC handles detection;
`robot_follow.py` runs on the D1 and calls the official movement SDK.
**For real following, start with [RUN_FOLLOW_TH.md](RUN_FOLLOW_TH.md).**
Running only the PC dashboard does not move the robot.

For direct PC teleoperation, use the separate `--teleop` robot bridge mode and
hold-to-move dashboard controls; see [the teleop instructions](RUN_FOLLOW_TH.md).
Teleop accepts bounded `vx`, `vy`, and `yaw_rate` commands and requires the
physical remote stop to remain available.

## Install once on the PC

```powershell
python -m pip install -r requirements.txt
```

## Camera-only setup with two PC terminals

Terminal 1 (keep open; replace the robot IP if needed):

```powershell
ssh -N -o ExitOnForwardFailure=yes -L 18554:127.0.0.1:8554 firefly@192.168.234.1
```

Terminal 2, from this project directory:

```powershell
python live_demo.py
```

Open http://127.0.0.1:8080. Stop an older demo with Ctrl+C before restarting.
The camera port and `/test` RTSP path must match the robot's camera service.
For a fixed-camera visitor zone, start `python live_demo.py --visitor-zone 0.1 0.1 0.9 0.9`.
During a manually guided walkthrough, enter a point name in the Survey photos panel
and click **บันทึกภาพจุดนี้** to save the current annotated frame for customer review.

## Automatic person following with the official SDK

Run `python live_demo.py` and open http://127.0.0.1:8080.
Each frame automatically selects whichever
detected person is nearest the horizontal image center. It can switch people
freely and does not preserve identity. People without tracker IDs are eligible.

The cyan box shows the current selection. The dashboard displays a **TARGET**
suggestion: TURN LEFT / TURN RIGHT when off-center, FORWARD when centered,
or HOLD when the person box occupies at least 65% of image height.
These are image heuristics, not distance measurements. The robot-side bridge
maps FORWARD to `move(0.15, 0, 0)` and turns to `move(0, 0, +/-0.2)`.
No person or camera data older than one second produces STOP. Selection
resumes automatically when fresh person detections arrive, including after
a camera reconnection. Existing object counts and event review remain available.

Real motion requires Linux Python 3.10, compatible D1 EDU firmware/SDK,
robot-local SDK network configuration, SDK control ownership, and a standing
robot. `prepare_robot.ps1` downloads a pinned official SDK and uploads the
bridge; it does not change firmware config or issue movement commands.
Use a reverse SSH tunnel so the bridge can read the PC's loopback dashboard.
See [the full installation and three-terminal instructions](RUN_FOLLOW_TH.md).

Launching the bridge with `--enable-motion` starts real following automatically.
Dashboard Stop/Resume controls permission; the robot reports SDK command results.
Those reports are not measured motion. Network/API/SDK failures attempt zero
velocity and terminate the bridge; restart it explicitly. A dead/hung process
or unavailable SDK can prevent delivery of stop commands: retain physical stop
control. No obstacle avoidance, patrol, or particular-person identification.

For a PC webcam test: `python live_demo.py --source 0`.
For tests: `python -m unittest test_events test_auto_target test_motion test_survey -v`.
On the robot camera, check two people crossing, no people, camera loss and
reconnection. SDK command flow is tested with a fake SDK; actual robot movement
and compatibility have NOT been validated because SSH to the robot timed out.

## Models

- `yolov8n.pt`: general model, filtered to person, chair, and dining table.
- `models/best.pt`: user-trained detection model with gun and knife classes.
  The launcher loads it automatically when present; otherwise it prints that
  weapon detection is OFF and runs general detection only.
- `yolo26n.pt`: used by the separate webcam example `test.py`, not the live launcher.

Weapon candidates use confidence 0.65 by default. Events require the same track
for at least three frames and one second. Review events in the dashboard.
Tracks do not identify people or establish who possesses an object.
The general object totals and weapon event totals are separate.

For a fixed camera, add `--visitor-zone X1 Y1 X2 Y2` to `live_demo.py` to
create a staff-verification event when a detected person enters the normalized
image region. The dashboard can show a browser notification after the operator
clicks **เปิดการแจ้งเตือนบนหน้าจอ** and grants permission. This reports a person
in a zone; it does not recognize identity or determine that someone is a stranger.
Do not use a frame-relative zone while the robot camera is moving.

`--preview-only` on `detect_web.py` disables detection. Use `live_demo.py` for
the combined demo. `/health` reports status; `stale=true` means no recent output.

## Validation and limits

Model loading, blank-frame inference/tracking, dual-model startup without camera
threads, and synthetic gun/knife event mapping were checked on the development PC.
Earlier test runs covered the base event dashboard. New visitor-zone and survey-photo
tests were added for this demo; rerun the full command above in a Python environment
before the live D1 walkthrough.
Weapon accuracy and the combined live camera performance have not been validated.
Two models may reduce frame rate on CPU. Dining table does not cover every table type.

Camera evidence, survey photos, event logs, local counts, backups, and temporary files are excluded
from Git. Model weights are included. `README_TH.md`, `START_BANK_TH.md`, and
`LIVE_DEMO_CHECK_TH.md` contain earlier setup notes; references there to missing
custom weights describe the earlier version before `models/best.pt` was added.

For the November customer demo outline and honest capability boundaries, see
[`CUSTOMER_DEMO_PLAN_TH.md`](CUSTOMER_DEMO_PLAN_TH.md).
