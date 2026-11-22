# Windows start script for the bridge: upstream daemon.sh / supervisor-windows.ps1 fail to start on some Windows
# machines, so this starts node directly. Usage: pwsh -File scripts/start-bridge.ps1  (already running: exits quietly)
# Comments are ASCII on purpose: Windows PowerShell 5.1 reads BOM-less UTF-8 scripts as the local code page.
$h = Join-Path $env:USERPROFILE '.claude-to-im'
$sk = Split-Path -Parent $PSScriptRoot
$pidFile = "$h\runtime\bridge.pid"

if (-not (Test-Path "$h\config.env")) { Write-Host "No $h\config.env yet: run /claude-to-im setup in Claude Code first."; exit 1 }
if (-not (Test-Path "$sk\dist\daemon.mjs")) { Write-Host "No dist\daemon.mjs: run npm install and npm run build in $sk first."; exit 1 }

if (Test-Path $pidFile) {
    $old = Get-Content $pidFile -ErrorAction SilentlyContinue
    if ($old -and (Get-Process -Id $old -ErrorAction SilentlyContinue | Where-Object ProcessName -eq 'node')) { exit 0 }
    Remove-Item $pidFile -Force
}

New-Item -ItemType Directory -Force "$h\runtime", "$h\logs" | Out-Null
if (Test-Path "$h\logs\bridge.log") { Move-Item "$h\logs\bridge.log" "$h\logs\bridge.prev.log" -Force }

$env:CLAUDECODE = $null
# Child processes (FunASR) inherit this; without UTF-8 the console uses the local code page and emoji output crashes it
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
# daemon.sh exports config.env into the environment; starting node directly has to do the same
foreach ($line in Get-Content "$h\config.env") {
    if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
        Set-Item "env:$($Matches[1])" $Matches[2].Trim().Trim('"').Trim("'")
    }
}
# Feishu websocket handshake through a local proxy returns 400: always connect Feishu hosts directly
$feishuHosts = '.feishu.cn,feishu.cn,.larksuite.com,.feishucdn.com,.bytedance.com'
$env:NO_PROXY = (@($env:NO_PROXY, $feishuHosts) | Where-Object { $_ }) -join ','
$env:no_proxy = $env:NO_PROXY
$p = Start-Process -FilePath (Get-Command node).Source -ArgumentList "`"$sk\dist\daemon.mjs`"" `
    -WorkingDirectory $sk -WindowStyle Hidden `
    -RedirectStandardOutput "$h\logs\bridge.log" -RedirectStandardError "$h\logs\bridge.err.log" -PassThru
Set-Content $pidFile $p.Id
Write-Host "Bridge started, PID $($p.Id). Logs: $h\logs\bridge.log"
