[CmdletBinding()]
param(
    [switch]$Apply,
    [switch]$UseDefaultModel,
    [string]$Model = "",
    [int]$Hours = 0
)
$ErrorActionPreference = "Stop"
$Base = Split-Path -Parent $MyInvocation.MyCommand.Path
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"
$env:PATH = "F:\hema\bin;" + $env:PATH
$python = (Get-Command python -ErrorAction Stop).Source
$runnerArgs = @((Join-Path $Base "runner.py"), "--trigger", "windows-task")
if ($Apply) { $runnerArgs += "--apply" }
if ($UseDefaultModel) { $runnerArgs += "--use-default-model" }
if ($Model) { $runnerArgs += @("--model", $Model) }
if ($Hours -gt 0) { $runnerArgs += @("--hours", "$Hours") }
try {
    & $python @runnerArgs
    exit $LASTEXITCODE
} catch {
    Write-Error $_
    exit 1
}
