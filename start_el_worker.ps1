$ErrorActionPreference = 'Stop'
$elRoot = $PSScriptRoot
$elRuntime = Join-Path $elRoot 'tmp\runtime'
New-Item -ItemType Directory -Path $elRuntime -Force | Out-Null
$elPidPath = Join-Path $elRuntime 'el-worker.pid'
$elPython = Join-Path $elRoot 'venv\Scripts\python.exe'
$elReadiness = Join-Path $elRoot 'scripts\check_worker_ready.py'
$elProcess = $null
if (Test-Path -LiteralPath $elPidPath) {
    $elPid = 0
    $null = [int]::TryParse((Get-Content -LiteralPath $elPidPath -Raw), [ref]$elPid)
    $elExisting = Get-CimInstance Win32_Process -Filter "ProcessId = $elPid" -ErrorAction SilentlyContinue
    if ($elExisting -and $elExisting.ExecutablePath -eq $elPython -and $elExisting.CommandLine -like '*app.tasks.celery_app*' -and $elExisting.CommandLine -like '*--queues=aide_el*') {
        $elProcess = Get-Process -Id $elPid -ErrorAction SilentlyContinue
        $readiness = & $elPython $elReadiness --el
        if ($elProcess -and $readiness -eq 'NOT_READY' -and $elExisting.CreationDate -lt (Get-Date).AddMinutes(-3)) {
            $work = & $elPython $elReadiness --el-inflight
            if ($work -ne 'IDLE') {
                throw "EL worker lost its heartbeat while a run is active. Check $elRuntime before restarting."
            }
            Write-Output "Replacing EL worker without heartbeat: $elPid"
            & taskkill.exe /PID $elPid /T /F | Out-Null
            if (Get-Process -Id $elPid -ErrorAction SilentlyContinue) {
                throw "Could not stop EL worker $elPid."
            }
            $elProcess = $null
        } elseif ($elProcess) {
            Write-Output "EL worker already running: $elPid"
        }
    }
}
# A dedicated queue lets EL wait for CAD/analysis jobs without blocking their worker.
# threads pool with concurrency=2 allows 2 EL sessions to run concurrently on Windows.
if ($null -eq $elProcess) {
    & $elPython $elReadiness --reset-el
    if ($LASTEXITCODE -ne 0) { throw 'Cannot connect to Redis before starting EL worker.' }
    $elProcess = Start-Process -FilePath $elPython -WorkingDirectory $elRoot -WindowStyle Hidden -PassThru -ArgumentList @(
        '-m','celery','-A','app.tasks.celery_app','worker','--pool=threads','--concurrency=2',
        '--queues=aide_el','--hostname=el@%h','--loglevel=INFO','--without-gossip','--without-mingle'
    ) -RedirectStandardOutput (Join-Path $elRuntime 'el-worker.stdout.log') -RedirectStandardError (Join-Path $elRuntime 'el-worker.stderr.log')
    Set-Content -LiteralPath $elPidPath -Value $elProcess.Id
    Write-Output "Started EL background worker: $($elProcess.Id)"
}

for ($attempt = 0; $attempt -lt 90; $attempt++) {
    if ($elProcess.HasExited) {
        throw "EL worker exited during startup. Check logs in $elRuntime"
    }
    $ready = & $elPython $elReadiness --el
    if ($ready -eq 'READY') {
        Write-Output "EL worker ready: $($elProcess.Id)"
        return
    }
    Start-Sleep -Seconds 2
}
throw "EL worker did not report readiness. Check logs in $elRuntime"
