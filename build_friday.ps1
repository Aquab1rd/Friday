$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    throw "The existing Python environment was not found at $python"
}

$uv = Join-Path $HOME 'llama-swap-kit\bin\uv\uv.exe'
if (Test-Path $uv) {
    Write-Host 'Installing desktop dependencies into Friday existing environment...' -ForegroundColor Cyan
    & $uv pip install --python $python PySide6 psutil PyInstaller
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
}
else {
    Write-Host 'uv was not found; using pip from Friday existing environment...' -ForegroundColor Yellow
    & $python -m pip install PySide6 psutil PyInstaller
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
}

Write-Host ''
Write-Host 'Building Friday.exe...' -ForegroundColor Cyan
& $python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name Friday `
    --icon (Join-Path $PSScriptRoot 'friday.ico') `
    --distpath (Join-Path $PSScriptRoot 'dist') `
    --workpath (Join-Path $PSScriptRoot 'build\pyinstaller') `
    --specpath (Join-Path $PSScriptRoot 'build') `
    (Join-Path $PSScriptRoot 'desktop_app.py')

if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed. See the output above.' }

$exe = Join-Path $PSScriptRoot 'dist\Friday.exe'
if (-not (Test-Path $exe)) { throw 'Build finished but Friday.exe was not found.' }

try {
    $shell = New-Object -ComObject WScript.Shell
    $programs = [Environment]::GetFolderPath('Programs')
    $shortcutPath = Join-Path $programs 'Friday.lnk'
    $shortcut = $shell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = $exe
    $shortcut.WorkingDirectory = $PSScriptRoot
    $shortcut.IconLocation = (Join-Path $PSScriptRoot 'friday.ico') + ',0'
    $shortcut.Description = 'Friday AI desktop control centre'
    $shortcut.Save()
    Write-Host "Start Menu shortcut created: $shortcutPath" -ForegroundColor Green
}
catch {
    Write-Host 'Could not create the Start Menu shortcut automatically; the EXE is still ready.' -ForegroundColor Yellow
}

Write-Host ''
Write-Host "BUILD COMPLETE: $exe" -ForegroundColor Green
Write-Host 'You can launch Friday from the Start Menu or dist\Friday.exe.'
Write-Host 'To pin it: search Friday in Start, right-click it, then choose Pin to taskbar.'
