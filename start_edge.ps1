$ErrorActionPreference = "Stop"

$edgeCandidates = @(
    "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
    "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe"
)
$edgePath = $edgeCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1

if (-not $edgePath) {
    Write-Error "Microsoft Edge was not found in its standard installation folders."
    exit 1
}

$profilePath = Join-Path $PSScriptRoot "edge_profile"
New-Item -ItemType Directory -Path $profilePath -Force | Out-Null

$edgeArguments = @(
    "--remote-debugging-address=127.0.0.1",
    "--remote-debugging-port=9222",
    "--user-data-dir=`"$profilePath`"",
    "https://eticket.railway.gov.bd/"
)

Start-Process -FilePath $edgePath -ArgumentList $edgeArguments | Out-Null
Write-Host "Started Microsoft Edge with its dedicated profile and localhost-only CDP on port 9222."
Write-Host "Log in and complete any CAPTCHA manually in Edge, then run: .\venv\Scripts\python.exe .\main.py"
