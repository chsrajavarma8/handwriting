# Build the Windows app: frontend first, then the PyInstaller one-folder app.
# Run from the repository root in PowerShell:  .\build.ps1
# Result: dist\Handwriting Notes\Handwriting Notes.exe
# Native tools write warnings to stderr; success is judged by exit codes below.
$ErrorActionPreference = "Continue"
$root = $PSScriptRoot

Write-Host "1/3 Frontend"
Push-Location "$root\frontend"
npm ci
if ($LASTEXITCODE -ne 0) { throw "npm ci failed" }
npm run build
if ($LASTEXITCODE -ne 0) { throw "frontend build failed" }
Pop-Location

Write-Host "2/3 Python environment"
Push-Location "$root\backend"
if (-not (Test-Path ".venv\Scripts\python.exe")) { py -3.12 -m venv .venv }
.\.venv\Scripts\python -m pip install --quiet -e ".[build]"
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

Write-Host "3/3 PyInstaller"
.\.venv\Scripts\python -m PyInstaller packaging\HandwritingNotes.spec --noconfirm --clean `
    --distpath "$root\dist" --workpath "$root\build\pyinstaller"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
Pop-Location

Write-Host "Done: $root\dist\Handwriting Notes\Handwriting Notes.exe"
