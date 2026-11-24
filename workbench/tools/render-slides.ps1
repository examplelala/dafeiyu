# Only a private document snapshot is opened; the user's original is never edited.
param([string]$Source, [string]$Destination, [Parameter(Mandatory=$true)][string]$OwnerFile, [switch]$Cleanup)
$ErrorActionPreference = 'Stop'

function Stop-OwnedPowerPoint {
    if (-not (Test-Path -LiteralPath $OwnerFile)) { return }
    $owner = Get-Content -LiteralPath $OwnerFile -Raw | ConvertFrom-Json
    $owned = Get-Process -Id $owner.pid -ErrorAction SilentlyContinue
    if ($owned -and $owned.ProcessName -eq 'POWERPNT' -and $owned.StartTime.ToUniversalTime().Ticks.ToString() -eq $owner.started) {
        Stop-Process -Id $owned.Id -Force -ErrorAction SilentlyContinue
    }
}
if ($Cleanup) { Stop-OwnedPowerPoint; exit }

$app = $null
$presentation = $null
$ownsApplication = $false
$exitCode = 0
try {
    # COM can reuse an interactive PowerPoint instance. Leave it alone if present.
    $before = @(Get-Process POWERPNT -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
    if ($before.Count -gt 0) { throw 'PowerPoint is in use' }
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class SlideWindowProcess {
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint processId);
}
'@
    $app = New-Object -ComObject PowerPoint.Application
    [uint32]$appProcess = 0
    [void][SlideWindowProcess]::GetWindowThreadProcessId([IntPtr]$app.HWND, [ref]$appProcess)
    if ($appProcess -eq 0 -or $before -contains $appProcess) { throw 'Cannot establish converter ownership' }
    $owned = Get-Process -Id $appProcess
    @{pid=$appProcess; started=$owned.StartTime.ToUniversalTime().Ticks.ToString()} | ConvertTo-Json -Compress | Set-Content -LiteralPath $OwnerFile -Encoding UTF8
    $ownsApplication = $true
    $app.AutomationSecurity = 3 # msoAutomationSecurityForceDisable: never run document macros.
    $app.DisplayAlerts = 1     # ppAlertsNone
    $presentation = $app.Presentations.Open($Source, -1, 0, 0)
    # ppSaveAsPDF produces one static page per slide, including images and layout.
    $presentation.SaveAs($Destination, 32)
} catch {
    $exitCode = 1
} finally {
    if ($presentation) {
        try { $presentation.Close() } catch {}
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($presentation)
    }
    if ($app) {
        if ($ownsApplication) { try { $app.Quit() } catch {} }
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($app)
    }
    [GC]::Collect()
    [GC]::WaitForPendingFinalizers()
    Stop-OwnedPowerPoint
}
exit $exitCode
