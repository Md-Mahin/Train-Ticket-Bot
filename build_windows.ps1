param(
    [string]$PythonPath = (Join-Path $PSScriptRoot "venv\Scripts\python.exe"),
    [string]$OutputDirectory = (Join-Path $PSScriptRoot "dist"),
    [string]$WorkDirectory = (Join-Path $PSScriptRoot "build\pyinstaller")
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    $pythonCommand = Get-Command python -ErrorAction Stop
    $PythonPath = $pythonCommand.Source
}

$targets = @(
    @{
        Name = "TrainTicketBot"
        Spec = Join-Path $PSScriptRoot "TrainTicketBot.spec"
    },
    @{
        Name = "TrainTicketCLI"
        Spec = Join-Path $PSScriptRoot "TrainTicketCLI.spec"
    }
)

foreach ($target in $targets) {
    $targetWorkDirectory = Join-Path $WorkDirectory $target.Name
    & $PythonPath -m PyInstaller `
        --clean `
        --noconfirm `
        --distpath $OutputDirectory `
        --workpath $targetWorkDirectory `
        $target.Spec

    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed for $($target.Name) with exit code $LASTEXITCODE."
    }
}
