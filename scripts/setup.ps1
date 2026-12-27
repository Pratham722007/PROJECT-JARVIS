# PROJECT JARVIS — local setup script (Windows PowerShell)
# Does NOT modify global PATH, system environment variables, or execution policies.
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent $ScriptDir
$VenvDir = Join-Path $ProjectRoot ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"

Write-Host "=== PROJECT JARVIS Setup ===" -ForegroundColor Cyan
Write-Host "Project root: $ProjectRoot"

function Find-Python312 {
    $expected = Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"
    if (Test-Path $expected) {
        return $expected
    }
    try {
        $resolved = & py -3.12 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $resolved -and (Test-Path $resolved.Trim())) {
            return $resolved.Trim()
        }
    } catch { }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) {
        try {
            $ver = & $cmd.Source -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
            if ($ver -and $ver.Trim() -eq "3.12") {
                return $cmd.Source
            }
        } catch { }
    }
    return $null
}

if (Test-Path $VenvPython) {
    $venvVer = & $VenvPython -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
    if ($venvVer.Trim() -ne "3.12") {
        Write-Error "Existing .venv uses Python $venvVer instead of 3.12. Refusing to delete automatically."
        exit 1
    }
    Write-Host "[OK] Reusing existing Python 3.12 virtual environment." -ForegroundColor Green
} else {
    $py312 = Find-Python312
    if (-not $py312) {
        Write-Error "Standalone Python 3.12 was not found. Install Python 3.12 from https://www.python.org/downloads/ and re-run."
        exit 1
    }
    Write-Host "Creating virtual environment using: $py312"
    & $py312 -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Failed to create .venv."
        exit 1
    }
    Write-Host "[OK] Created .venv." -ForegroundColor Green
}

Write-Host "Installing minimal dependencies from requirements-dev.txt..."
& $VenvPython -m pip install --disable-pip-version-check -r (Join-Path $ProjectRoot "requirements-dev.txt")
if ($LASTEXITCODE -ne 0) {
    Write-Error "Dependency installation failed."
    exit 1
}

Write-Host "Installing local jarvis package in editable mode..."
& $VenvPython -m pip install --disable-pip-version-check --no-build-isolation --no-deps -e $ProjectRoot
if ($LASTEXITCODE -ne 0) {
    Write-Error "Editable package install failed."
    exit 1
}

Write-Host "Running pip check..."
& $VenvPython -m pip check
if ($LASTEXITCODE -ne 0) {
    Write-Error "Dependency consistency check failed."
    exit 1
}

Write-Host ""
Write-Host "[OK] PROJECT JARVIS Phase 1 setup complete." -ForegroundColor Green
Write-Host "Launch with: .\run_jarvis.bat   or   .\.venv\Scripts\python.exe main.py"
Write-Host "Diagnostics: .\run_jarvis.bat --doctor"
