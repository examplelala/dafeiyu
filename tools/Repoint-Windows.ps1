#Requires -Version 5.1
<#
  把大肥鱼的 Windows 入口（计划任务 + 快捷方式）从旧目录改到 F:\dafeiyu。
  默认只预演；加 -Apply 才写入。改计划任务需要管理员 PowerShell。

  用法：
    .\tools\Repoint-Windows.ps1                 # 预演
    .\tools\Repoint-Windows.ps1 -Apply          # 只改计划任务/快捷方式
    .\tools\Repoint-Windows.ps1 -Apply -StopOld -SyncData -Start   # 一条龙
#>
[CmdletBinding()]
param(
    [switch]$Apply,
    [switch]$StopOld,
    [switch]$SyncData,
    [switch]$Start
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$OldWorkbench = 'F:\hema\agent-runs\reminder'
$OldCompanion = 'F:\hema\agent-runs\fish-companion'
$NewRoot      = 'F:\dafeiyu'
$NewWorkbench = Join-Path $NewRoot 'workbench'
$NewCompanion = Join-Path $NewRoot 'companion'
$Pythonw      = 'E:\Python3.10\pythonw.exe'

function Convert-PathText {
    param([string]$Text)
    if ([string]::IsNullOrEmpty($Text)) { return $Text }
    $Text = $Text -replace [regex]::Escape($OldWorkbench), $NewWorkbench
    $Text = $Text -replace [regex]::Escape($OldCompanion), $NewCompanion
    return $Text
}

Write-Host "模式: $(if ($Apply) { '写入' } else { '预演（加 -Apply 才修改）' })"

if ($StopOld) {
    Write-Host '== 停止旧目录进程 =='
    $old = Get-CimInstance Win32_Process | Where-Object {
        $_.CommandLine -and (
            $_.CommandLine -like '*agent-runs\reminder\serve.py*' -or
            $_.CommandLine -like '*agent-runs\fish-companion\launcher.py*' -or
            $_.CommandLine -like '*fish-companion\runtime*standalone.js*'
        )
    }
    foreach ($p in $old) {
        Write-Host ("  停止 PID {0}: {1}" -f $p.ProcessId, $p.Name)
        if ($Apply) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
    }
    if (-not $old) { Write-Host '  没有发现旧进程（可能已经退出）' }
    if ($Apply) {
        Start-Sleep -Seconds 3
        foreach ($port in 8765, 8767) {
            $listener = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
            if ($listener) { Write-Warning "端口 $port 仍在监听（PID $($listener.OwningProcess)），请手动退出后再继续" }
        }
    }
}

if ($SyncData) {
    Write-Host '== 同步运行数据（仅覆盖，不删除目标） =='
    if (-not $Apply) {
        Write-Host "  [预演] $OldWorkbench -> $NewWorkbench"
        Write-Host "  [预演] $OldCompanion\data -> $NewCompanion\data"
    } else {
        foreach ($name in 'reminder.sqlite3', 'reminder.sqlite3-wal', 'reminder.sqlite3-shm', 'manager.key', 'context.md') {
            $src = Join-Path $OldWorkbench $name
            if (Test-Path -LiteralPath $src) { Copy-Item -LiteralPath $src -Destination $NewWorkbench -Force }
        }
        if (Test-Path -LiteralPath (Join-Path $OldWorkbench 'auto-state')) {
            robocopy (Join-Path $OldWorkbench 'auto-state') (Join-Path $NewWorkbench 'auto-state') /E /NFL /NDL /NJH /NJS /R:1 /W:1 | Out-Null
        }
        if (Test-Path -LiteralPath (Join-Path $OldCompanion 'data')) {
            robocopy (Join-Path $OldCompanion 'data') (Join-Path $NewCompanion 'data') /E /NFL /NDL /NJH /NJS /R:1 /W:1 | Out-Null
        }
        Write-Host '  数据已同步'
    }
}

Write-Host '== 计划任务 =='
$taskCount = 0
foreach ($task in (Get-ScheduledTask | Where-Object { $_.TaskPath -notlike '\Microsoft\*' })) {
    $actions = @()
    $dirty = $false
    $skip = $false
    foreach ($action in $task.Actions) {
        $newExecute = Convert-PathText $action.Execute
        $newArgs    = Convert-PathText $action.Arguments
        $newWorkDir = Convert-PathText $action.WorkingDirectory
        if ([string]$newExecute -ne [string]$action.Execute -or [string]$newArgs -ne [string]$action.Arguments -or [string]$newWorkDir -ne [string]$action.WorkingDirectory) { $dirty = $true }
        if ([string]::IsNullOrEmpty($newExecute)) { $skip = $true; break }
        if ([string]::IsNullOrEmpty($newArgs)) {
            $copy = New-ScheduledTaskAction -Execute $newExecute
        } else {
            $copy = New-ScheduledTaskAction -Execute $newExecute -Argument $newArgs
        }
        if (-not [string]::IsNullOrEmpty($newWorkDir)) { $copy.WorkingDirectory = $newWorkDir }
        $actions += $copy
    }
    if ($skip) {
        Write-Warning ("  {0}{1} 含非 EXE 动作，已跳过" -f $task.TaskPath, $task.TaskName)
        continue
    }
    if (-not $dirty -or $actions.Count -eq 0) { continue }
    $taskCount++
    Write-Host ("  {0}{1}" -f $task.TaskPath, $task.TaskName)
    foreach ($a in $actions) { Write-Host ("    {0} {1}" -f $a.Execute, $a.Arguments) }
    if ($Apply) {
        try {
            Set-ScheduledTask -TaskName $task.TaskName -TaskPath $task.TaskPath -Action $actions | Out-Null
            Write-Host '    已更新'
        } catch {
            Write-Warning ("    更新失败：{0}" -f $_.Exception.Message)
        }
    }
}
if ($taskCount -eq 0) { Write-Host '  没有需要改的计划任务' }

Write-Host '== 快捷方式 =='
$shell = New-Object -ComObject WScript.Shell
$shortcutRoots = @(
    [Environment]::GetFolderPath('Desktop'),
    [Environment]::GetFolderPath('CommonDesktopDirectory'),
    [Environment]::GetFolderPath('StartMenu'),
    [Environment]::GetFolderPath('CommonStartMenu'),
    [Environment]::GetFolderPath('Startup')
) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -Unique
$lnkCount = 0
foreach ($root in $shortcutRoots) {
    $links = Get-ChildItem -LiteralPath $root -Filter *.lnk -Recurse -ErrorAction SilentlyContinue
    foreach ($lnk in $links) {
        try { $sc = $shell.CreateShortcut($lnk.FullName) } catch { continue }
        if ([string]::IsNullOrEmpty($sc.TargetPath)) { continue }
        $newTarget = Convert-PathText $sc.TargetPath
        $newArgs   = Convert-PathText $sc.Arguments
        $newWorkDir = Convert-PathText $sc.WorkingDirectory
        if ([string]$newTarget -eq [string]$sc.TargetPath -and [string]$newArgs -eq [string]$sc.Arguments -and [string]$newWorkDir -eq [string]$sc.WorkingDirectory) { continue }
        $lnkCount++
        Write-Host ("  {0}" -f $lnk.FullName)
        Write-Host ("    -> {0} {1}" -f $newTarget, $newArgs)
        if ($Apply) {
            $sc.TargetPath = $newTarget
            $sc.Arguments = $newArgs
            $sc.WorkingDirectory = $newWorkDir
            $sc.Save()
        }
    }
}
if ($lnkCount -eq 0) { Write-Host '  没有需要改的快捷方式' }

if ($Start) {
    Write-Host '== 启动新目录的小鱼 =='
    if (-not $Apply) {
        Write-Host "  [预演] $Pythonw $NewCompanion\launcher.py"
    } else {
        $launcher = Join-Path $NewCompanion 'launcher.py'
        if (-not (Test-Path -LiteralPath $Pythonw)) { throw "找不到 $Pythonw" }
        Start-Process -FilePath $Pythonw -ArgumentList ('"' + $launcher + '"') -WorkingDirectory $NewCompanion
        Write-Host '  已启动，稍等 10 秒后访问 http://127.0.0.1:8765 检查'
    }
}

if (-not $Apply) { Write-Host '预演结束；确认无误后加 -Apply 执行。' }
