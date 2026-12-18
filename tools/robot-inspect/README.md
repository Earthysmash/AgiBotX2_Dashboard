# Robot inspection (read-only)

What is left here is what the console's error messages point to: the X2's map-service **license error**, read in
full so it can be sent to AgiBot after-sales (see `x2console/errors.py`). The scripts only read logs, process lists and
file names - nothing is written, started, stopped or published on the robot, and no service is called.

| File | What it does |
|---|---|
| `x2-inspect.ps1` | Runs `inspect<Stage>.sh` on the robot over SSH (**you type the robot password**) and saves what it prints in `output\` (git-ignored) |
| `inspect9.sh` | soc1 (10.0.1.41): why the map / localization services answer 404 - uptime, ports, processes, one message of the system-mode and module-state topics, recent log lines |
| `inspect10.sh` | soc1: the map manager's license error in full, since which boot it happens, license lines of other modules, license file names and dates (contents not read), software version files |

Run from the project folder. PowerShell blocks `.ps1` files by default, so allow this one run:

```powershell
powershell -ExecutionPolicy Bypass -File tools\robot-inspect\x2-inspect.ps1 -Target agi@10.0.1.41 -Stage 10
```

The output contains the robot's internal addresses, process list and serial number, so it stays on this PC.
