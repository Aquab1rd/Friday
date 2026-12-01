# Desktop launcher: same startup logic as run.ps1, but keeps helper PowerShell windows hidden.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = "$PSScriptRoot\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw 'Not set up yet. Run setup.ps1 first.' }

$config = Get-Content "$PSScriptRoot\config.toml" -Raw
$url = if ($config -match '(?m)^url\s*=\s*"([^"]+)"') { $Matches[1] } else { 'http://127.0.0.1:8080' }
$folders = @(if ($config -match '(?m)^folder\s*=\s*"([^"]+)"') { $Matches[1] }) + '..\llama-swap-kit', '..\LocalAI'

function Test-Kit {
    try { (Invoke-WebRequest "$url/health" -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200 }
    catch { $false }
}

if (-not (Test-Kit)) {
    $start = $folders |
        ForEach-Object { Join-Path $PSScriptRoot "$_\start.ps1" } |
        Where-Object { Test-Path $_ } |
        Select-Object -First 1

    if (-not $start) {
        throw "The inference kit is not running and was not found next to this folder. Check [kit] folder in config.toml."
    }

    Write-Output 'Starting the inference kit...'
    Start-Process powershell.exe -WindowStyle Hidden -ArgumentList @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$start`""
    )

    foreach ($i in 1..60) {
        if (Test-Kit) { break }
        Start-Sleep -Seconds 1
    }
    if (-not (Test-Kit)) { throw 'The inference kit did not come up within a minute.' }
}

Write-Output 'Starting Friday...'
& $python -m agentd
