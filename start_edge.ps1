$ErrorActionPreference = "Stop"

$pythonPath = Join-Path $PSScriptRoot "venv\Scripts\python.exe"
if (-not (Test-Path $pythonPath)) {
    Write-Error "Project Python environment was not found at $pythonPath."
    exit 1
}

$launcher = 'from browser_manager import detect_default_browser, launch_default_browser; browser = detect_default_browser(); launch_default_browser(browser); print(f"Started {browser.name} with localhost-only CDP on port 9222. Complete login and CAPTCHA manually.")'
& $pythonPath -c $launcher
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
