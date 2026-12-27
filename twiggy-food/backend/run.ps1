param(
    [int]$Port = 8006
)

$ErrorActionPreference = "Stop"
$BackendDirectory = $PSScriptRoot
$Python = Join-Path $BackendDirectory ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $Python)) {
    throw "Backend virtual environment not found at '$Python'. Create it with 'py -m venv .venv' and install dependencies with 'pip install -e .'."
}

& $Python -m uvicorn app.main:app --app-dir $BackendDirectory --port $Port
exit $LASTEXITCODE
