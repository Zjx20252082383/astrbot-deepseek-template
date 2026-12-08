# boot_all.ps1 —— 开机/登录后一次性把两头拉起
#
# 背景（2026-12-07 实测）：18:29 整机卡死，18:42–18:47 Windows 更新连着重启两次。
# 18:47 开机后 AstrBot 与 snowluma 都没起来：BotAstrBot 只有一个 2026-11-01 23:59 的
# 一次性时间触发，没有开机/登录触发器；snowluma 从来只能手动起。结果是 18:47→20:43
# 近两小时静默断连（6185/6199 无监听、3000/3001 无监听、QQ 挂不上）。
#
# 本脚本的职责就一件事：开机或登录后，先起协议端、再起 AstrBot，都幂等。
#   · 3001 已在听 → 不重复起 snowluma
#   · 6199 已在听 → 不重复起 AstrBot
#   · 日志追加到 ops\watchdog\boot_all.log
#
# 由计划任务 BotBootAll（AtLogOn 触发）调用，不手工敲。

$ErrorActionPreference = 'Continue'
$root = 'E:\Users\zjx\Desktop\deepseek接QQ小号'
$wlog = Join-Path $root 'ops\watchdog\boot_all.log'
if (-not (Test-Path -LiteralPath (Split-Path $wlog))) {
    New-Item -ItemType Directory -Force -Path (Split-Path $wlog) | Out-Null
}

function Write-Log([string]$m) {
    $ts = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    Add-Content -LiteralPath $wlog -Value "[$ts] $m" -Encoding UTF8
}

function Test-Port([int]$p) {
    try { return [bool](Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction Stop) }
    catch { return $false }
}

Write-Log "boot_all 启动，PID=$PID"

# 1) 协议端 snowluma（HTTP 3000 / WS 3001）
if (Test-Port 3001) {
    Write-Log 'snowluma 已在运行（3001 在听），跳过'
} else {
    Write-Log 'snowluma 未运行，拉起'
    Start-Process -FilePath 'wscript.exe' -ArgumentList ('"' + (Join-Path $root 'ops\startup\snowluma_service_hidden.vbs') + '"') -WindowStyle Hidden
    $deadline = (Get-Date).AddSeconds(90)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 3
        if (Test-Port 3001) { break }
    }
    if (Test-Port 3001) { Write-Log 'snowluma 已就绪（3001 在听）' }
    else { Write-Log '!! snowluma 90 秒内没起来，见 ops\watchdog\snowluma_boot.log' }
}

# 2) AstrBot（6185 dashboard/桌宠、6199 OneBot WS）
if (Test-Port 6199) {
    Write-Log 'AstrBot 已在运行（6199 在听），跳过'
} else {
    Write-Log 'AstrBot 未运行，启动计划任务 BotAstrBot'
    schtasks /Run /TN 'BotAstrBot' | Out-Null
    $deadline = (Get-Date).AddSeconds(120)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 3
        if (Test-Port 6199) { break }
    }
    if (Test-Port 6199) { Write-Log 'AstrBot 已就绪（6199 在听）' }
    else { Write-Log '!! AstrBot 120 秒内没起来，请跑 ops\startup\restart_bot.ps1 看自检' }
}

# 3) 收尾：报一次端口快照，方便事后对账
foreach ($p in 6185, 6191, 6199, 3001) {
    $st = 'DOWN'
    if (Test-Port $p) { $st = 'LISTEN' }
    Write-Log ("端口 {0}: {1}" -f $p, $st)
}
Write-Log 'boot_all 结束'
