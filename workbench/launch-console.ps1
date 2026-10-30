$ErrorActionPreference = 'Stop'
$basePath = Split-Path -Parent $MyInvocation.MyCommand.Path
$url = 'http://127.0.0.1:8765/'
$pythonPath = 'E:\Python3.10\python.exe'
$launchMutex = New-Object System.Threading.Mutex($false, 'Local\ReminderConsoleDesktopLauncher')
$hasLock = $false
function Test-Console {
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 2
        return ([int]$response.StatusCode -eq 200 -and $response.Content -match '大肥鱼')
    } catch { return $false }
}
try {
    $hasLock = $launchMutex.WaitOne(25000)
    if (-not $hasLock) { throw '另一个启动操作尚未完成，请稍后重试。' }
    if (-not (Test-Console)) {
        if (-not (Test-Path -LiteralPath $pythonPath)) { throw "找不到 Python：$pythonPath" }
        $existingListener = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
        if ($existingListener) { throw '8765 端口已被其他服务占用，请检查后重试。' }
        $servePath = Join-Path $basePath 'serve.py'
        $serverProcess = Start-Process -FilePath $pythonPath -ArgumentList @('-u', ('"' + $servePath + '"'), '--no-browser') -WorkingDirectory $basePath -WindowStyle Hidden -RedirectStandardOutput (Join-Path $basePath 'console-launch.stdout.log') -RedirectStandardError (Join-Path $basePath 'console-launch.stderr.log') -PassThru
        $ready = $false
        for ($attempt = 0; $attempt -lt 20; $attempt++) {
            Start-Sleep -Milliseconds 500
            if (Test-Console) { $ready = $true; break }
            if ($serverProcess.HasExited) { break }
        }
        if (-not $ready) { throw "管理页启动失败。请查看：$basePath\console-launch.stderr.log" }
    }
    Start-Process $url
} catch {
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show($_.Exception.Message, '提醒管家启动失败', 'OK', 'Error') | Out-Null
    exit 1
} finally {
    if ($hasLock) { $launchMutex.ReleaseMutex() }
    $launchMutex.Dispose()
}
