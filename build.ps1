# Build the Windows app: frontend first, then the PyInstaller one-folder app.
# Run from the repository root in PowerShell:  .\build.ps1
# Results: dist\Handwriting Notes\Handwriting Notes.exe (folder app), dist\HandwritingNotes-Portable.exe
# (single file) and dist\HandwritingNotes-Windows.zip (the folder app, zipped for download).
# Native tools write warnings to stderr; success is judged by exit codes below.
$ErrorActionPreference = "Continue"
$root = $PSScriptRoot

Write-Host "1/4 Frontend"
Push-Location "$root\frontend"
npm ci
if ($LASTEXITCODE -ne 0) { throw "npm ci failed" }
npm run build
if ($LASTEXITCODE -ne 0) { throw "frontend build failed" }
Pop-Location

Write-Host "2/4 Python environment"
Push-Location "$root\backend"
if (-not (Test-Path ".venv\Scripts\python.exe")) { py -3.12 -m venv .venv }
.\.venv\Scripts\python -m pip install --quiet -e ".[build]"
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

Write-Host "3/4 PyInstaller"
.\.venv\Scripts\python -m PyInstaller packaging\HandwritingNotes.spec --noconfirm --clean `
    --distpath "$root\dist" --workpath "$root\build\pyinstaller"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
Pop-Location

Write-Host "4/4 Zip"
$zip = "$root\dist\HandwritingNotes-Windows.zip"
if (Test-Path $zip) { Remove-Item $zip -Force }
Compress-Archive -Path "$root\dist\Handwriting Notes" -DestinationPath $zip

Write-Host "Done:"
Write-Host "  $root\dist\Handwriting Notes\Handwriting Notes.exe"
Write-Host "  $root\dist\HandwritingNotes-Portable.exe"
Write-Host "  $zip"
