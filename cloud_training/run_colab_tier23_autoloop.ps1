$ErrorActionPreference = "Continue"
$colab = (Get-Command colab -ErrorAction SilentlyContinue).Source
if (-not $colab) { $colab = Join-Path $HOME ".local\bin\colab.exe" }
$root = Split-Path -Parent $PSScriptRoot
$script = Join-Path $root "cloud_training\train_tier2_tier3_progressive.py"
$session = "symscore_tier3"

Write-Output "[1/4] Verifying Colab GPU session '$session'..."
& $colab status -s $session 2>&1
if ($LASTEXITCODE -ne 0) {
    $env:COLAB_CLI_ASSIGN_RETRIES = "0"
    $env:COLAB_CLI_REQUEST_TIMEOUT = "30"
    & $colab new --gpu T4 --high-mem -s $session 2>&1
    if ($LASTEXITCODE -ne 0) {
        & $colab new --gpu T4 -s $session 2>&1
        if ($LASTEXITCODE -ne 0) { throw "Failed to provision Colab GPU session." }
    }
}

Write-Output "[2/4] Uploading train_tier2_tier3_progressive.py to Colab VM..."
& $colab upload -s $session $script /content/train_tier2_tier3_progressive.py
if ($LASTEXITCODE -ne 0) { throw "Failed to upload training script." }

Write-Output "[3/4] Launching DETACHED Tier 2 -> Tier 3 progressive daemon on Colab..."
$launchPy = Join-Path $env:TEMP "symscore_launch_t23.py"
@'
import os, subprocess, sys, time, torch
print(f"HARDWARE: GPU={torch.cuda.get_device_name(0)} VRAM={torch.cuda.get_device_properties(0).total_memory/1024**3:.1f}GB CPUs={os.cpu_count()}", flush=True)
os.makedirs("/content/tier23_work", exist_ok=True)
pid_file = "/content/tier23_work/train.pid"
log_file = "/content/tier23_work/train.log"

already = False
if os.path.exists(pid_file):
    try:
        old_pid = int(open(pid_file).read().strip())
        os.kill(old_pid, 0)
        print(f"ALREADY_RUNNING pid={old_pid}", flush=True)
        already = True
    except Exception:
        pass

if not already:
    cmd = [
        sys.executable, "-u", "/content/train_tier2_tier3_progressive.py",
        "--tier2-samples", "8000",
        "--tier3-samples", "30000",
        "--eval-samples", "200",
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
'@ | Set-Content -Path $launchPy -Encoding UTF8

& $colab exec -s $session -f $launchPy --timeout 60
if ($LASTEXITCODE -ne 0) { throw "Failed to launch detached Tier 2/3 daemon." }

$pollPy = Join-Path $env:TEMP "symscore_poll_t23.py"
@'
import json, os, pathlib
work = pathlib.Path("/content/tier23_work")
alive, pid_val = False, None
if (work / "train.pid").exists():
    try:
        pid_val = int((work / "train.pid").read_text().strip())
        os.kill(pid_val, 0)
        alive = True
    except Exception:
        alive = False
st = {}
if (work / "status.json").exists():
    try:
        st = json.loads((work / "status.json").read_text(encoding="utf-8"))
    except Exception:
        pass
tail = ""
if (work / "train.log").exists():
    lines = [ln.strip() for ln in (work / "train.log").read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    tail = " | ".join(lines[-3:])
t2_ready = (work / "symscore_tier2_lora.zip").exists()
print("POLL_JSON:" + json.dumps({"alive": alive, "pid": pid_val, "status": st, "t2_ready": t2_ready, "tail": tail[-420:]}, ensure_ascii=False), flush=True)
'@ | Set-Content -Path $pollPy -Encoding UTF8

$pollOut = Join-Path $env:TEMP "symscore_poll_t23_out.txt"
$pollErr = Join-Path $env:TEMP "symscore_poll_t23_err.txt"
$t2Downloaded = $false
$consecutiveErrs = 0

Write-Output "[3.5/4] Monitoring Tier 2 -> Tier 3 progress (45s short polls with hard local kill timeout)..."
while ($true) {
    Start-Sleep -Seconds 45
    $p = Start-Process -FilePath $colab -ArgumentList @("exec", "-s", $session, "-f", $pollPy, "--timeout", "30") -NoNewWindow -PassThru -RedirectStandardOutput $pollOut -RedirectStandardError $pollErr
    $ok = $p.WaitForExit(45000)
    if (-not $ok) {
        try { $p.Kill() } catch {}
        $consecutiveErrs++
        Write-Output "[$(Get-Date -Format 'HH:mm:ss')] Poll local timeout ($consecutiveErrs), retrying..."
        if ($consecutiveErrs -ge 60) { throw "Lost Colab session after 60 poll timeouts." }
        Start-Sleep -Seconds 15
        continue
    }
    if ($p.ExitCode -ne 0) {
        $consecutiveErrs++
        Write-Output "[$(Get-Date -Format 'HH:mm:ss')] Poll blip ($consecutiveErrs), retrying..."
        if ($consecutiveErrs -ge 60) { throw "Lost Colab session after 60 poll errors." }
        Start-Sleep -Seconds 20
        continue
    }
    $consecutiveErrs = 0
    $lines = @(Get-Content $pollOut -ErrorAction SilentlyContinue)
    $jline = ($lines | Where-Object { $_ -like "POLL_JSON:*" } | Select-Object -Last 1)
    if (-not $jline) { continue }
    $pl = ($jline -replace '^POLL_JSON:', '') | ConvertFrom-Json
    $phase = $pl.status.phase
    Write-Output "[$(Get-Date -Format 'HH:mm:ss')] alive=$($pl.alive) phase=$phase step=$($pl.status.step)/$($pl.status.max_steps) loss=$($pl.status.loss) | $($pl.tail)"

    # Auto-download Tier 2 artifacts as soon as Tier 2 finishes (while Tier 3 continues!)
    if ($pl.t2_ready -and -not $t2Downloaded) {
        Write-Output "[Tier 2 Ready!] Downloading Tier 2 LoRA bundle & Sixiangqu benchmark..."
        $bdir = Join-Path $root "workspace_runs\tier123_benchmark"
        $t2dir = Join-Path $root "models\handwritten_omr_tier2"
        $t2zip = Join-Path $env:TEMP "symscore_tier2_lora.zip"
        & $colab download -s $session /content/tier23_work/symscore_tier2_lora.zip $t2zip 2>&1
        & $colab download -s $session /content/tier23_work/tier2_results.json "$bdir\tier2_results.json" 2>&1
        & $colab download -s $session /content/tier23_work/tier2_sixiangqu_p1.abc "$bdir\tier2_sixiangqu_p1.abc" 2>&1
        & $colab download -s $session /content/tier23_work/tier1_shared_eval.json "$bdir\tier1_shared_eval.json" 2>&1
        if (Test-Path $t2zip) {
            if (Test-Path $t2dir) { Remove-Item $t2dir -Recurse -Force }
            Expand-Archive -Path $t2zip -DestinationPath $t2dir -Force
            Write-Output "TIER2_INSTALLED -> $t2dir"
            $t2Downloaded = $true
        }
    }

    if ($phase -eq "completed") { break }
    if (-not $pl.alive) {
        Write-Output "ERROR: Detached Tier 2/3 process exited prematurely! Last log:"
        Write-Output $pl.tail
        exit 1
    }
}

Write-Output "[4/4] ALL TIERS (1 -> 2 -> 3) COMPLETED! Downloading Tier 3 weights & comparison report, then releasing Colab VM..."
$bdir = Join-Path $root "workspace_runs\tier123_benchmark"
$t3zip = Join-Path $env:TEMP "symscore_tier3_lora.zip"
& $colab download -s $session /content/tier23_work/symscore_tier3_lora.zip $t3zip
& $colab download -s $session /content/tier23_work/tier3_results.json "$bdir\tier3_results.json"
& $colab download -s $session /content/tier23_work/tier3_sixiangqu_p1.abc "$bdir\tier3_sixiangqu_p1.abc"
& $colab download -s $session /content/tier23_work/comparison_report.json "$bdir\comparison_report.json"

foreach ($dst in @((Join-Path $root "models\handwritten_omr"), (Join-Path $env:LOCALAPPDATA "GracefulMelody\UserData\models\handwritten_omr"))) {
    if (Test-Path $dst) { Remove-Item $dst -Recurse -Force }
    New-Item -ItemType Directory -Path $dst -Force | Out-Null
    Expand-Archive -Path $t3zip -DestinationPath $dst -Force
    Write-Output "TIER3_INSTALLED -> $dst"
}

Write-Output "Stopping Colab VM '$session' to halt CCU billing..."
& $colab stop -s $session 2>&1
Write-Output "ALL_DONE_TIERS_1_2_3=true"
