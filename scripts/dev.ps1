# ProofPilot (砺知) 2.0 · 一键零 Docker 本地启动脚本 (Windows PowerShell)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot

Write-Host "[ProofPilot 2.0] Starting FastAPI backend on http://127.0.0.1:8000 ..." -ForegroundColor Cyan
$backend = Start-Process -PassThru -NoNewWindow -FilePath "uv" -ArgumentList @("--directory", "$Root\backend", "run", "uvicorn", "proofpilot.api.main:app", "--host", "127.0.0.1", "--port", "8000")

Write-Host "[ProofPilot 2.0] Starting ProofPilot Studio UI on http://127.0.0.1:5175 ..." -ForegroundColor Green
try {
    Push-Location "$Root\frontend"
    npm run dev
} finally {
    Pop-Location
    if ($backend -and -not $backend.HasExited) {
        Stop-Process -Id $backend.Id -Force
    }
}
