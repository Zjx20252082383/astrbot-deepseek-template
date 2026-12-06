# restart_bot.ps1 —— 唯一的重启入口
#
# 为什么要这个脚本（2026-11-16 实测）：
#   当天出现 12 个 boot 编号，即重启约 12 次，token 只有前一天的 9%，
#   前缀缓存命中率却掉到 30.3%（前一天 48.3%）。每次重启后头 3~5 轮全是
#   全价重算，一次约 0.02~0.03 元，12 次就是 0.3 元——比"聊得多"贵得多。
#
# 纪律：
#   1. 改代码攒着，一次重启收全部；不为了单个小改动重启。
#   2. 只在三种情况重启：结构性改动（新模块/改 import）、插件加载失败、
#      用户明确要求。纯文本/常量改动一律攒到下一天。
#   3. 每次重启都跑本脚本，重启后立刻打印自检结果，坏在当场而不是坏在聊天里。
#
# 用法：
#   pwsh -File ops\startup\restart_bot.ps1
#   pwsh -File ops\startup\restart_bot.ps1 -Wait 30      # 放宽等待秒数

param(
    [int]$Wait = 25
)

$ErrorActionPreference = 'Stop'
$log = 'E:\Users\zjx\Desktop\deepseek接QQ小号\data\logs\astrbot.log'
$port = 6199

function Get-BotPid {
    try {
        $c = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction Stop
        return ($c | Select-Object -First 1).OwningProcess
    } catch {
        return $null
    }
}

$oldPid = Get-BotPid
if ($oldPid) {
    Write-Host "停止旧进程 PID=$oldPid"
    Stop-Process -Id $oldPid -Force
    Start-Sleep -Seconds 2
} else {
    Write-Host "端口 $port 没有监听进程，直接启动"
}

$lenBefore = if (Test-Path -LiteralPath $log) { (Get-Item -LiteralPath $log).Length } else { 0 }

Write-Host "启动计划任务 BotAstrBot"
schtasks /Run /TN "BotAstrBot" | Out-Null

# 轮询等端口起来，不盲目 sleep
$deadline = (Get-Date).AddSeconds($Wait + 20)
$newPid = $null
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 2
    $newPid = Get-BotPid
    if ($newPid -and $newPid -ne $oldPid) { break }
}

if (-not $newPid) {
    Write-Host "!! 端口 $port 在 $($Wait+20) 秒内没有恢复监听，请手工检查"
    exit 1
}
Write-Host "新进程 PID=$newPid"

# 给插件加载留点时间
Start-Sleep -Seconds 8

# 只看本次重启新增的日志
$tail = ''
if (Test-Path -LiteralPath $log) {
    $fs = New-Object IO.FileStream($log, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    try {
        $fs.Seek($lenBefore, [IO.SeekOrigin]::Begin) | Out-Null
        $sr = New-Object IO.StreamReader($fs, [Text.Encoding]::UTF8)
        $tail = $sr.ReadToEnd()
    } finally {
        $fs.Dispose()
    }
}

Write-Host ''
Write-Host '===== 本次启动自检 ====='
# 注意：「工作集恢复」不在这里作断言。它第一次启动必然不出现（.sticky.json
# 还不存在，首次写盘要等第一次检索成功），设成必需项会让每一次"干净的首次
# 启动"都误报失败。它只在下面单独打印，作为信息项。
$checks = @(
    @{ name = 'OneBot 适配器';  kw = '适配器已连接';           want = $true  },
    @{ name = '记忆链路';       kw = '记忆链路就绪';           want = $true  },
    @{ name = '插件加载失败';   kw = '加载失败';                want = $false },
    @{ name = 'Traceback';      kw = 'Traceback (most recent';  want = $false }
)

$failed = @()
foreach ($c in $checks) {
    $hit = $tail.Contains($c.kw)
    $ok = ($hit -eq $c.want)
    $mark = if ($ok) { 'OK  ' } else { 'FAIL' }
    if (-not $ok) { $failed += $c.name }
    Write-Host ("[{0}] {1}（{2}）" -f $mark, $c.name, $c.kw)
}

# toolrag 索引与工作集条数
if ($tail -match '\[toolrag\] 索引就绪：(\d+) 个工具') { Write-Host "工具索引：$($Matches[1]) 个" }
if ($tail -match '\[toolrag-sticky\] 从磁盘恢复 (\d+) 个会话') { Write-Host "工作集恢复：$($Matches[1]) 个会话" } else { Write-Host "工作集恢复：无（首次启动或文件为空，属正常）" }

Write-Host ''
# 自检失败必须非 0 退出：日志里打了 WARN 但进程继续跑，是这个脚本最可能的
# 骗人方式——看到"启动完成"就以为没事，实际工作集是空的、工具全丢。
if ($failed.Count -gt 0) {
    Write-Host "!! 自检未通过：$($failed -join '、')"
    Write-Host '   进程可能仍在运行但状态不对，请先看日志再继续。'
    exit 2
}

Write-Host '重启完成，自检全过。下一次重启前，先把要改的东西攒齐。'
