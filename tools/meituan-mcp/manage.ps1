param([ValidateSet('start','stop','restart','status')][string]$Action = 'status')
$ErrorActionPreference = 'Stop'
$serviceRoot = $PSScriptRoot
$stateRoot = Join-Path $serviceRoot '.local'
$servicePort = if ($env:MEITUAN_MCP_PORT) { [int]$env:MEITUAN_MCP_PORT } else { 18080 }
$pidPath = if ($env:MEITUAN_MCP_PIDFILE) { $env:MEITUAN_MCP_PIDFILE } else { 'F:\temp\meituan-mcp.pid' }

function Get-ServiceOwner {
    $listener = Get-NetTCPConnection -LocalPort $servicePort -State Listen -ErrorAction SilentlyContinue
    if (-not $listener) { return $null }
    if (@($listener).Count -ne 1 -or $listener.LocalAddress -ne '127.0.0.1') { throw 'Unexpected listener; refusing to change processes' }
    $ownerProcess = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $listener.OwningProcess)
    if (-not (Test-Path $pidPath)) { throw 'Missing food MCP PID file; refusing to change processes' }
    $savedId = [int](Get-Content $pidPath -Raw).Trim()
    if ($ownerProcess.Name -ne 'node.exe' -or $ownerProcess.ProcessId -ne $savedId -or $ownerProcess.CommandLine -notmatch 'server\.js(?:"|\s|$)') {
        throw 'Food MCP process identity mismatch; refusing to change processes'
    }
    return $ownerProcess
}

function Stop-FoodService {
    $ownerProcess = Get-ServiceOwner
    if (-not $ownerProcess) { return }
    try {
        $health = Invoke-RestMethod -Uri ('http://127.0.0.1:' + $servicePort + '/health') -TimeoutSec 3
        if ($health.platforms | Where-Object { $_.pending -gt 0 }) { throw 'Food queries are still running; stop deferred' }
    } catch {
        if ($_.Exception.Message -notmatch '\(404\)|\(405\)') { throw }
    }
    $children = Get-CimInstance Win32_Process | Where-Object {
        $_.ParentProcessId -eq $ownerProcess.ProcessId -and $_.Name -eq 'chrome.exe'
    }
    foreach ($child in $children) {
        & taskkill.exe /PID $child.ProcessId /T /F | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Could not stop owned browser; refusing to continue restart' }
    }
    Stop-Process -Id $ownerProcess.ProcessId
    for ($attempt = 0; $attempt -lt 20; $attempt++) {
        if (-not (Get-NetTCPConnection -LocalPort $servicePort -State Listen -ErrorAction SilentlyContinue)) { break }
        Start-Sleep -Milliseconds 200
    }
    if (Get-NetTCPConnection -LocalPort $servicePort -State Listen -ErrorAction SilentlyContinue) { throw 'Food MCP did not stop' }
    Remove-Item $pidPath -Force -ErrorAction SilentlyContinue
}

function Start-FoodService {
    $existing = Get-ServiceOwner
    if ($existing) { Write-Output 'Food MCP is already running'; return }
    New-Item -ItemType Directory -Path $stateRoot -Force | Out-Null
    $nodeExe = if ($env:MEITUAN_NODE) { $env:MEITUAN_NODE } else { (Get-Command node.exe -ErrorAction Stop).Source }
    $scriptPath = Join-Path $serviceRoot 'server.js'
    $startedProcess = Start-Process -FilePath $nodeExe -ArgumentList ('"' + $scriptPath + '"') -WorkingDirectory $serviceRoot -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $stateRoot 'server.stdout.log') -RedirectStandardError (Join-Path $stateRoot 'server.stderr.log')
    Set-Content -Path $pidPath -Value $startedProcess.Id -Encoding ascii
    for ($attempt = 0; $attempt -lt 25; $attempt++) {
        Start-Sleep -Milliseconds 200
        if ($startedProcess.HasExited) { throw 'Food MCP exited; inspect .local/server.stderr.log' }
        try {
            $health = Invoke-RestMethod -Uri ('http://127.0.0.1:' + $servicePort + '/health') -TimeoutSec 1
            if ($health.ok) { Write-Output ('Food MCP ready, version ' + $health.version); return }
        } catch {}
    }
    throw 'Food MCP startup was not confirmed; inspect .local logs before retrying'
}

switch ($Action) {
    'start' { Start-FoodService }
    'stop' { Stop-FoodService }
    'restart' { Stop-FoodService; Start-FoodService }
    'status' {
        $ownerProcess = Get-ServiceOwner
        if (-not $ownerProcess) { Write-Output 'Food MCP is stopped'; exit 1 }
        Invoke-RestMethod -Uri ('http://127.0.0.1:' + $servicePort + '/health') -TimeoutSec 3 | ConvertTo-Json -Depth 8
    }
}
