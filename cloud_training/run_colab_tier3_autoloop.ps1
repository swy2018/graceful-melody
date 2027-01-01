$ErrorActionPreference = "Continue"
$colab = (Get-Command colab -ErrorAction SilentlyContinue).Source
if (-not $colab) { $colab = Join-Path $HOME ".local\bin\colab.exe" }
$root = Split-Path -Parent $PSScriptRoot
$script = Join-Path $root "cloud_training\train_tier3_cli.py"
$session = "symscore_tier3"

Write-Output "[1/4] Checking existing Colab GPU session '$session'..."
& $colab status -s $session 2>&1
if ($LASTEXITCODE -ne 0) {
    $provisioned = $false
    foreach ($gpu in @("A100", "H100", "L4", "G4", "T4")) {
        Write-Output "Trying to provision Colab GPU: $gpu..."
        if ($gpu -eq "T4") {
            & $colab new --gpu T4 --high-mem -s $session 2>&1
            if ($LASTEXITCODE -ne 0) { & $colab new --gpu T4 -s $session 2>&1 }
        } else {
            & $colab new --gpu $gpu -s $session 2>&1
        }
        if ($LASTEXITCODE -eq 0) {
            $provisioned = $true
            Write-Output "Provisioned GPU=$gpu for session '$session'!"
            break
        }
    }
    if (-not $provisioned) { throw "Failed to provision any Colab GPU session." }
}

Write-Output "[2/4] Uploading train_tier3_cli.py to Colab VM..."
& $colab upload -s $session $script /content/train_tier3_cli.py
if ($LASTEXITCODE -ne 0) { throw "Failed to upload train_tier3_cli.py" }

Write-Output "[3/4] Launching DETACHED Tier 3 training daemon on Colab VM (immune to WebSocket drops)..."
$launchCode = @"
import os, subprocess, sys, time, torch
print(f"HARDWARE: GPU={torch.cuda.get_device_name(0)} VRAM={torch.cuda.get_device_properties(0).total_memory/1024**3:.1f}GB CPUs={os.cpu_count()}", flush=True)
os.makedirs("/content/tier3_work", exist_ok=True)
pid_file = "/content/tier3_work/train.pid"
log_file = "/content/tier3_work/train.log"

already_running = False
if os.path.exists(pid_file):
    try:
        old_pid = int(open(pid_file).read().strip())
        os.kill(old_pid, 0)
        print(f"ALREADY_RUNNING pid={old_pid}", flush=True)
        already_running = True
    except Exception:
        pass

if not already_running:
    extra = ["--skip-deps"] if os.path.exists("/content/tier3_work/data/train.jsonl") else []
    cmd = [
        sys.executable, "-u", "/content/train_tier3_cli.py",
        "--samples", "30000",
        "--eval-samples", "300",
        "--epochs", "1",
        "--base-model", "Qwen/Qwen2.5-VL-3B-Instruct",
        *extra,
    ]
    lf = open(log_file, "a", encoding="utf-8")
    lf.write(f"\n=== LAUNCH {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())} cmd={cmd} ===\n")
    lf.flush()
    p = subprocess.Popen(
        cmd,
        stdout=lf,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )
    with open(pid_file, "w") as pf:
        pf.write(str(p.pid))
    print(f"LAUNCHED_DETACHED pid={p.pid}", flush=True)
"@

$launchCode | & $colab exec -s $session --timeout 60
if ($LASTEXITCODE -ne 0) { throw "Failed to launch detached training daemon." }

Write-Output "[3.5/4] Monitoring detached Colab training (short reconnectable polls every 45s)..."
$pollCode = @"
import json, os, pathlib
work = pathlib.Path("/content/tier3_work")
pid_alive = False
pid_val = None
if (work / "train.pid").exists():
    try:
        pid_val = int((work / "train.pid").read_text().strip())
        os.kill(pid_val, 0)
        pid_alive = True
    except Exception:
        pid_alive = False
status = {}
if (work / "status.json").exists():
    try:
        status = json.loads((work / "status.json").read_text(encoding="utf-8"))
    except Exception:
        pass
tail = ""
if (work / "train.log").exists():
    lines = [ln.strip() for ln in (work / "train.log").read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    tail = " | ".join(lines[-3:])
print("POLL_JSON:" + json.dumps({"alive": pid_alive, "pid": pid_val, "status": status, "tail": tail[-400:]}, ensure_ascii=False), flush=True)
"@

$pollScriptFile = Join-Path $env:TEMP "symscore_colab_poll.py"
$pollCode | Set-Content -Path $pollScriptFile -Encoding UTF8
$pollOutFile = Join-Path $env:TEMP "symscore_colab_poll_out.txt"
$pollErrFile = Join-Path $env:TEMP "symscore_colab_poll_err.txt"

$consecutiveErrs = 0
while ($true) {
    Start-Sleep -Seconds 45
    $p = Start-Process -FilePath $colab -ArgumentList @("exec", "-s", $session, "-f", $pollScriptFile, "--timeout", "30") -NoNewWindow -PassThru -RedirectStandardOutput $pollOutFile -RedirectStandardError $pollErrFile
    $finished = $p.WaitForExit(45000)
    if (-not $finished) {
        try { $p.Kill() } catch {}
        $consecutiveErrs++
        Write-Output "[$(Get-Date -Format 'HH:mm:ss')] Poll local timeout ($consecutiveErrs): killed hung colab.exe, retrying in 15s..."
        if ($consecutiveErrs -ge 60) { throw "Lost Colab session after 60 consecutive poll failures." }
        Start-Sleep -Seconds 15
        continue
    }
    $out = @(Get-Content $pollOutFile -ErrorAction SilentlyContinue)
    if ($p.ExitCode -ne 0) {
        $consecutiveErrs++
        $errLine = (Get-Content $pollErrFile -ErrorAction SilentlyContinue | Select-Object -Last 1)
        Write-Output "[$(Get-Date -Format 'HH:mm:ss')] Poll blip ($consecutiveErrs): $errLine — retrying in 20s..."
        if ($consecutiveErrs -ge 60) {
            throw "Lost Colab session after 60 consecutive poll failures."
        }
        Start-Sleep -Seconds 20
        continue
    }
    $consecutiveErrs = 0
    $jsonLine = ($out | Where-Object { $_ -like "POLL_JSON:*" } | Select-Object -Last 1)
    if (-not $jsonLine) {
        Write-Output "[$(Get-Date -Format 'HH:mm:ss')] Poll raw: $($out | Select-Object -Last 2)"
        continue
    }
    $payload = ($jsonLine -replace '^POLL_JSON:', '') | ConvertFrom-Json
    $phase = $payload.status.phase
    $step = $payload.status.step
    $maxSteps = $payload.status.max_steps
    $loss = $payload.status.loss
    Write-Output "[$(Get-Date -Format 'HH:mm:ss')] alive=$($payload.alive) phase=$phase step=$step/$maxSteps loss=$loss | $($payload.tail)"

    if ($phase -eq "completed") {
        break
    }
    if (-not $payload.alive) {
        Write-Output "ERROR: Detached training process exited before completion! Last log:"
        Write-Output $payload.tail
        exit 1
    }
}

Write-Output "[4/4] Training completed! Downloading LoRA bundle and releasing Colab VM..."
Set-Location $root
uv run python cloud_training/check_and_fetch_tier3.py --session $session --auto-stop
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Output "ALL_DONE_TIER3_INSTALLED=true"
