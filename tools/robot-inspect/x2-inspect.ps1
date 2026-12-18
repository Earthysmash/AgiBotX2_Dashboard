param([string]$Target = 'agi@10.0.1.41', [string]$Stage = '10', [string]$OutDir = '')
# Runs inspect<Stage>.sh (READ-ONLY) on the robot over SSH. You type the password; output is saved locally.
# Output goes to .\output\ (git-ignored: it contains the robot's internal network details and serial number).
# Run it from the project folder; PowerShell blocks .ps1 files by default, so allow this one run:
#   powershell -ExecutionPolicy Bypass -File tools\robot-inspect\x2-inspect.ps1 -Target agi@10.0.1.41 -Stage 10
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$script = Join-Path $here "inspect$Stage.sh"
if (-not (Test-Path $script)) {
    $stages = (Get-ChildItem $here -Filter 'inspect*.sh' | ForEach-Object { $_.BaseName -replace '^inspect', '' }) -join ', '
    Write-Host "There is no inspect$Stage.sh here. Stages: $stages" -ForegroundColor Yellow
    exit 1
}
if (-not $OutDir) { $OutDir = Join-Path $here 'output' }
New-Item -ItemType Directory -Force $OutDir | Out-Null
$sh = [IO.File]::ReadAllText($script) -replace "`r`n", "`n"
$b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($sh))
$out = Join-Path $OutDir ("output$Stage-" + ($Target -replace '[^\w.]', '_') + ".txt")
Write-Host "READ-ONLY inspection$Stage of $Target - type the robot password when asked." -ForegroundColor Cyan
ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new $Target "echo $b64 | base64 -d | bash" | Tee-Object -FilePath $out
if (Test-Path $out) {
    (Get-Content $out) | Set-Content $out -Encoding utf8
    Write-Host "Saved: $out" -ForegroundColor Green
} else {
    Write-Host "Nothing saved: the SSH login did not complete (wrong password, or the password prompt timed out). Run it again." -ForegroundColor Yellow
}
