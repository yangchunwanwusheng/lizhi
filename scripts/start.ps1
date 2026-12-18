$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    uv --directory backend sync --locked --python 3.13
    if ($LASTEXITCODE) { throw 'Backend installation failed' }
    uv --directory services/jiuwen sync --locked --python 3.12
    if ($LASTEXITCODE) { throw 'Workflow installation failed' }
    Push-Location frontend
    try {
        npm.cmd ci --prefer-offline --no-audit --no-fund
        if ($LASTEXITCODE) { throw 'Frontend installation failed' }
        npm.cmd run build
        if ($LASTEXITCODE) { throw 'Frontend build failed' }
    } finally { Pop-Location }
    & '.\backend\.venv\Scripts\python.exe' -B -X utf8 '.\scripts\studio.py'
    if ($LASTEXITCODE) { throw 'Studio could not start' }
} finally { Pop-Location }
