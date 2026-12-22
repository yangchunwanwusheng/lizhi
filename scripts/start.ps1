# 砺知本机一键启动：检查环境、装依赖、构建页面、启动。重复运行只补有变化的部分。
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$root = Split-Path -Parent $PSScriptRoot

function Stop-Start([string]$Message) {
    Write-Host ''
    Write-Host "启动失败：$Message" -ForegroundColor Red
    exit 1
}

function Step([string]$Message) { Write-Host "==> $Message" -ForegroundColor Cyan }

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Stop-Start '没找到uv。先运行 winget install astral-sh.uv ，关掉这个窗口、重新打开再试。'
}
function Assert-Node {
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
        Stop-Start '没找到Node.js。先运行 winget install OpenJS.NodeJS.LTS ，关掉这个窗口、重新打开再试。'
    }
    $node = (node --version).TrimStart('v')
    if ([int]($node -split '[.]')[0] -lt 22) {
        Stop-Start "Node.js版本是$node，需要22或更新。运行 winget upgrade OpenJS.NodeJS.LTS 后重试。"
    }
}

Push-Location $root
try {
    # .env里也可以改端口，和scripts/studio.py读法一致
    $ports = @{ STUDIO_PORT = 18962; STUDIO_WORKFLOW_PORT = 18960 }
    foreach ($name in @($ports.Keys)) {
        $value = [Environment]::GetEnvironmentVariable($name)
        if (-not $value -and (Test-Path '.env')) {
            $line = Get-Content '.env' -Encoding UTF8 | Where-Object { $_ -match "^$name *= *[0-9]+" } | Select-Object -Last 1
            if ($line) { $value = ($line -split '=', 2)[1].Trim() }
        }
        if ($value) { $ports[$name] = [int]$value }
    }
    foreach ($name in @($ports.Keys)) {
        # 先查端口：装完几分钟依赖才发现被占就太晚了
        try {
            $probe = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $ports[$name])
            $probe.Start()
            $probe.Stop()
        } catch {
            Stop-Start "端口$($ports[$name])被别的程序占着。可能砺知已经开着了；否则关掉占用它的程序，或者换一个端口：`$env:$name='29000' 之后再运行。"
        }
    }

    $network = '多半是网络问题，检查网络或代理后重新运行即可，已经下载的部分不会重下。'
    Step '安装后端依赖（第一次要下载Python和依赖，需要几分钟）'
    uv --directory backend sync --locked --python 3.13
    if ($LASTEXITCODE) { Stop-Start "后端依赖没装上。$network" }
    Step '安装工作流依赖'
    uv --directory services/jiuwen sync --locked --python 3.12
    if ($LASTEXITCODE) { Stop-Start "工作流依赖没装上。$network" }

    Push-Location frontend
    try {
        # 发行包自带构建好的页面，源码没改过就直接用，不需要Node.js
        $built = Get-Item 'dist/index.html' -ErrorAction SilentlyContinue
        $sources = @(Get-ChildItem src, public -Recurse -File) + @(Get-Item index.html, vite.config.ts, package-lock.json)
        if (-not $built -or ($sources | Where-Object { $_.LastWriteTime -gt $built.LastWriteTime })) {
            Assert-Node
            $installed = Get-Item 'node_modules/.package-lock.json' -ErrorAction SilentlyContinue
            if (-not $installed -or $installed.LastWriteTime -lt (Get-Item 'package-lock.json').LastWriteTime) {
                Step '安装页面依赖'
                npm.cmd ci --prefer-offline --no-audit --no-fund
                if ($LASTEXITCODE) { Stop-Start "页面依赖没装上。$network" }
            }
            Step '构建页面'
            npm.cmd run build
            if ($LASTEXITCODE) { Stop-Start '页面构建没通过，原因在上面几行。' }
        }
    } finally { Pop-Location }

    Step "启动砺知，出现网址后用浏览器打开 http://127.0.0.1:$($ports.STUDIO_PORT)/ ，按Ctrl+C停止"
    & '.\backend\.venv\Scripts\python.exe' -B -X utf8 '.\scripts\studio.py'
    if ($LASTEXITCODE) { Stop-Start "砺知退出了（退出码$LASTEXITCODE）。如果不是你自己停的，原因在上面的日志里。" }
} finally { Pop-Location }
