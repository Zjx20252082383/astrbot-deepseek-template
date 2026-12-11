# Bot watchdog: checks RVC / AstrBot / OneBot v11 every run, restarts if down.
# 路径按脚本位置推导：$wd = watchdog，$base = 仓库根（= AstrBot 运行根）
$wd = $PSScriptRoot
$base = Split-Path -Parent (Split-Path -Parent $wd)
$log = Join-Path $base "data\watchdog.log"

# 机器人小号（QQ 登录号）不写死：环境变量 SHIHAI_BOT_QID 优先，其次 watchdog\bot_qid.txt。
# 该文件在本机维护、已被 .gitignore 排除；都没有时不带 --from-multiple-login 只是少登录一个号。
$BotQid = $env:SHIHAI_BOT_QID
if (-not $BotQid) {
    $qidFile = Join-Path $wd 'bot_qid.txt'
    if (Test-Path -LiteralPath $qidFile) { $BotQid = (Get-Content -LiteralPath $qidFile -Raw).Trim() }
}
$QqLoginArg = if ($BotQid) { "--from-multiple-login $BotQid" } else { "" }

function Log($msg) {
    try {
        if ((Test-Path $log) -and ((Get-Item $log).Length -gt 5MB)) {
            Get-Content $log -Tail 200 | Set-Content $log -Encoding UTF8
        }
        "$([DateTime]::Now.ToString('MM-dd HH:mm:ss')) $msg" | Add-Content $log -Encoding UTF8
    } catch {}
}

function Test-Port($port) {
    try {
        $c = New-Object Net.Sockets.TcpClient
        $iar = $c.BeginConnect('127.0.0.1', $port, $null, $null)
        if ($iar.AsyncWaitHandle.WaitOne(1500) -and $c.Connected) { $c.Close(); return $true }
        $c.Close(); return $false
    } catch { return $false }
}

function CooldownOk($name, $seconds) {
    $f = "$wd\cool_$name.txt"
    if (Test-Path $f) {
        $last = (Get-Item $f).LastWriteTime
        if (((Get-Date) - $last).TotalSeconds -lt $seconds) { return $false }
    }
    Set-Content -Path $f -Value "1" -Encoding ASCII
    return $true
}

# QQ 当前版本的 background.js 路径（QQ 升级后目录名会变，不能写死版本号）
# 注意：application.asar 是打包文件，background.js 在它内部，Test-Path 查不到，
# 所以只能校验 asar 本体存在；versions 下也可能残留升级中途的目录，需逐个跳过。
function Get-QQBgPath {
    $vdir = 'C:\Program Files\Tencent\QQNT\versions'
    if (-not (Test-Path -LiteralPath $vdir)) { return $null }
    $vers = Get-ChildItem -LiteralPath $vdir -Directory -ErrorAction SilentlyContinue |
            Sort-Object Name -Descending
    foreach ($v in $vers) {
        $asar = Join-Path $v.FullName 'resources\app\application.asar'
        if ((Test-Path -LiteralPath $asar) -and (Get-Item -LiteralPath $asar).Length -gt 5MB) {
            return ($v.FullName + '\resources\app\application.asar\background.js')
        }
    }
    return $null
}

# 心跳（2026-12-09）：每轮无论动没动手都写一行，守护自己死了才看得见。
# 之前只在"动手"时写日志，12-03 起脚本解析失败一行没跑，data\watchdog.log 停在
# 09:33 却没人发现——补这一行就是为了让"停摆"自己暴露出来。
Log ("hb pid={0} rvc={1} astrbot={2} serve={3} snowluma={4}" -f $PID, `
     (Test-Port 18888), (Test-Port 6199), (Test-Port 6191), (Test-Port 5099))

# 1) RVC service on 18888# 2026-11-24 踩到的坑：python 被外部杀掉后，计划任务短时间内还挂着 Running，
# 这时 schtasks /Run 会静默返回 -1（Last Result: -1），服务不会起来。
# 所以 schtasks 之后再等 12 秒复核，还是不通就直接起进程，不再依赖任务状态。
if (-not (Test-Port 18888)) {
    if (CooldownOk 'rvc' 180) {
        Log "RVC down -> schtasks Run RVCService"
        schtasks /Run /TN "RVCService" 2>&1 | Out-Null
        $up = $false
        for ($i = 0; $i -lt 4; $i++) {
            Start-Sleep -Seconds 3
            if (Test-Port 18888) { $up = $true; break }
        }
        if (-not $up) {
            Log "RVC still down after schtasks -> start python directly"
            Start-Process -FilePath 'E:\AI\rvc-ai-cover\runtime\python.exe' `
                -ArgumentList 'tools\ai_cover_service.py' `
                -WorkingDirectory 'E:\AI\rvc-ai-cover' -WindowStyle Hidden
        }
    }
}

# 2) AstrBot: 6199 must be listening
if (-not (Test-Port 6199)) {
    if (CooldownOk 'astrbot' 240) {
        Log "AstrBot down -> schtasks Run BotAstrBot"
        schtasks /Run /TN "BotAstrBot" | Out-Null
    }
}

# 2a) 日记漏写补跑：23:35 后当天仍无正文，经现有 cron API 建一次性任务。
# 脚本内部有同日次数与重试间隔限制；23:35 前只检查本地时间，不发网络请求。
$diaryCatchup = Join-Path $wd 'diary_catchup.py'
$pythonExe = 'C:\Users\zjx\AppData\Local\Programs\Python\Python311\python.exe'
if ((Test-Port 6185) -and (Test-Path -LiteralPath $diaryCatchup) -and (Test-Path -LiteralPath $pythonExe)) {
    & $pythonExe $diaryCatchup 2>&1 | Out-Null
}

# 2b) serve: 6191 must be listening（观测台 / 手机 App 的后端；它掉了手机端就是 "Connection refused"）
# 2026-11-26 事故：凌晨 01:25 被外部杀掉，无人拉起，手机端与观测台全黑 19 小时
if (-not (Test-Port 6191)) {
    if (CooldownOk 'serve' 300) {
        Log "serve down (6191) -> start serve_service_hidden.vbs"
        Start-Process wscript.exe -ArgumentList ('"{0}"' -f (Join-Path $base "ops\startup\serve_service_hidden.vbs"))
    }
}

# 2c) 遥测录制: 没有端口可探，只看进程。它停了 assets\history.jsonl 就不再增长，时间曲线变旧
# 2026-11-26 事故：03:09 之后 history.jsonl 不再写入
$pyw = 'C:\Users\zjx\AppData\Local\Programs\Python\Python311\pythonw.exe'
$telCount = @(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" -ErrorAction SilentlyContinue |
             Where-Object { $_.CommandLine -like '*遥测录制.py*' }).Count
if ($telCount -eq 0 -and (Test-Path -LiteralPath $pyw)) {
    if (CooldownOk 'telemetry' 300) {
        Log "telemetry down -> start pythonw 遥测录制.py"
        Start-Process -FilePath $pyw -ArgumentList '遥测录制.py' `
            -WorkingDirectory (Join-Path $base 'src\front_end') -WindowStyle Hidden
    }
}

# 3) SnowLuma: webui 5099 responding. QQ login itself is manual (scan QR);
# offline mode: user intentionally took the bot offline - do NOT restart
$botMode = "online"
$modeFile = "$wd\mode.txt"
if (Test-Path $modeFile) { $botMode = (Get-Content $modeFile -Raw).Trim() }
if ($botMode -eq "offline") { return }

# 4) QQ 掉线检测（2026-11-18 事故：凌晨 1:45 起 0 条 TCP，进程看着还活着，
#    但收不到也发不出，静默 7.5 小时；watchdog 只看端口，全程无感）
#    判据：进程在 + 到腾讯服务器 0 条 Established 连接，持续 300 秒才动手
#    offline 模式在上一段已经 return，这里只管 online
$qqExe = 'C:\Program Files\Tencent\QQNT\QQ.exe'
$qqMain = Get-CimInstance Win32_Process -Filter "Name='QQ.exe'" -ErrorAction SilentlyContinue |
          Where-Object { $_.CommandLine -notmatch '--type=' } | Select-Object -First 1
$zeroFile = Join-Path $wd 'qq_zero_since.txt'

if (-not $qqMain) {
    # 进程整个没了（崩溃/被关）——online 模式下直接拉起
    if (CooldownOk 'qqrelaunch' 900) {
        # 优先复用上次成功启动用过的 background.js，其次按版本目录推
        $bg = $null
        $bpFile = Join-Path $wd 'qq_bgpath.txt'
        if (Test-Path $bpFile) {
            $cand = (Get-Content $bpFile -Raw).Trim()
            if ($cand) {
                $asar = $cand.Replace('\background.js', '')
                if (Test-Path -LiteralPath $asar) { $bg = $cand }
            }
        }
        if (-not $bg) { $bg = Get-QQBgPath }
        Log "QQ process missing -> launch"
        if ($bg) {
            Start-Process -FilePath $qqExe -ArgumentList ('"{0}" {1}' -f $bg, $QqLoginArg)
        } else {
            Start-Process -FilePath $qqExe -ArgumentList $QqLoginArg
        }
        Remove-Item $zeroFile -ErrorAction SilentlyContinue
    }
} else {
    $qqPid = $qqMain.ProcessId
    $qqConn = @(Get-NetTCPConnection -OwningProcess $qqPid -State Established -ErrorAction SilentlyContinue).Count
    if ($qqConn -gt 0) {
        # 有连接就正常，清掉计时
        Remove-Item $zeroFile -ErrorAction SilentlyContinue
    } else {
        # 零连接计时；PID 变了说明 QQ 已重启过，重新计
        $since = $null
        if (Test-Path $zeroFile) {
            $raw = (Get-Content $zeroFile -Raw).Trim()
            if ($raw -match '^(\d{9,})#(\d+)$' -and $Matches[2] -eq "$qqPid") { $since = [long]$Matches[1] }
        }
        if (-not $since) {
            Set-Content -Path $zeroFile -Value ("{0}#{1}" -f [long][DateTimeOffset]::Now.ToUnixTimeSeconds(), $qqPid) -Encoding ASCII
            Log "QQ pid=$qqPid 0 connections - grace timer started"
        } else {
            $age = [long][DateTimeOffset]::Now.ToUnixTimeSeconds() - $since
            if ($age -ge 300 -and (CooldownOk 'qqrelogin' 900)) {
                # 从原命令行取 background.js 与账号，QQ 升级也不会失效；取不到再按版本目录推
                $bgPath = $null
                $uin = $BotQid
                if ($qqMain.CommandLine -match '"(?<p>[^"]*background\.js)"') { $bgPath = $Matches['p'] }
                if ($qqMain.CommandLine -match 'from-multiple-login\s+(\d{5,})') { $uin = $Matches[1] }
                # 记住这次实际用过的路径，下次进程不在时优先复用它
                if ($bgPath) { Set-Content -Path "$wd\qq_bgpath.txt" -Value $bgPath -Encoding ASCII }
                if (-not $bgPath) { $bgPath = Get-QQBgPath }
                Log "QQ offline ${age}s (pid=$qqPid, 0 conn) -> kill + relaunch uin=$uin"
                taskkill /PID $qqPid /T /F 2>&1 | Out-Null
                Start-Sleep -Seconds 3
                if ($bgPath) {
                    Start-Process -FilePath $qqExe -ArgumentList ('"{0}" --from-multiple-login {1}' -f $bgPath, $uin)
                } else {
                    Start-Process -FilePath $qqExe -ArgumentList ('--from-multiple-login {0}' -f $uin)
                }
                Remove-Item $zeroFile -ErrorAction SilentlyContinue
            }
        }
    }
}

# 4b) SnowLuma 收信健康（2026-12-10 事故：QQ 的收信路径从 13:17 起哑了 87 分钟，
#     进程、端口、反向 WS 全都 Established，只看进程等于看不见；她那晚一句话
#     都没收到，watchdog 却一直报 snowluma=True）
#     判据来源：logs\snowluma-YYYY-MM-DD.log 里的
#     [Hook] receive path stale / receive path recovered，纯文件读取，不走 5099
function Get-SnowlumaRecvState {
    param([string]$LogDir)
    if (-not (Test-Path -LiteralPath $LogDir)) { return $null }
    $names = @()
    foreach ($off in 0,1,2) {
        $dname = (Get-Date).AddDays(-$off).ToString('yyyy-MM-dd')
        $p = Join-Path $LogDir ('snowluma-' + $dname + '.log')
        if (Test-Path -LiteralPath $p) { $names += $p }
    }
    $latestTs = $null
    $latestUp = $null
    foreach ($p in $names) {
        $dayStr = [regex]::Match([IO.Path]::GetFileName($p), '\d{4}-\d{2}-\d{2}').Value
        if (-not $dayStr) { continue }
        $dayTs = ([DateTimeOffset]::ParseExact($dayStr, 'yyyy-MM-dd', $null)).ToUnixTimeSeconds()
        try { $lines = @(Get-Content -LiteralPath $p -Tail 200 -ErrorAction Stop) } catch { continue }
        foreach ($line in $lines) {
            $low = $line.ToLower()
            if ($low.Contains('receive path stale')) { $ev = $false }
            elseif ($low.Contains('receive path recovered') -or $low.Contains('login detected') -or $low.Contains('receive health armed')) { $ev = $true }
            else { continue }
            $ts = $dayTs
            $m = [regex]::Match($line, '(\d{2}):(\d{2}):(\d{2})')
            if ($m.Success) {
                $ts = $dayTs + [int]$m.Groups[1].Value * 3600 + [int]$m.Groups[2].Value * 60 + [int]$m.Groups[3].Value
            }
            if (($null -eq $latestTs) -or ($ts -ge $latestTs)) { $latestTs = $ts; $latestUp = $ev }
        }
    }
    if ($null -eq $latestTs) { return $null }
    if (([DateTimeOffset]::Now.ToUnixTimeSeconds() - $latestTs) -gt 86400) { return $null }
    return $latestUp
}

$recvState = Get-SnowlumaRecvState (Join-Path $base 'logs')
if ($recvState -eq $false) {
    # 收信哑了：杀 snowluma 的 node 再拉一次。只重启 SnowLuma，不动 QQ 客户端——
    # 这条判据成立时 QQ 进程和 TCP 都是好的，杀 QQ 等于把一个正常的登录态打掉。
    if (CooldownOk 'snowluma_recv' 900) {
        Log "SnowLuma receive path stale -> kill node + restart snowluma_service_hidden.vbs"
        Get-CimInstance Win32_Process -Filter "Name='node.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -like '*snowluma*' } |
            ForEach-Object { taskkill /PID $_.ProcessId /T /F 2>&1 | Out-Null }
        Start-Sleep -Seconds 2
        Start-Process wscript.exe -ArgumentList ('"{0}"' -f (Join-Path $base "ops\startup\snowluma_service_hidden.vbs"))
    }
}

$snowOk = Test-Port 5099
if (-not $snowOk) {
    if (CooldownOk 'snowluma' 300) {
        Log "SnowLuma down -> restart snowluma_service_hidden.vbs (QQ must be running & logged in)"
        Start-Process wscript.exe -ArgumentList ('"{0}"' -f (Join-Path $base "ops\startup\snowluma_service_hidden.vbs"))
    }
}

