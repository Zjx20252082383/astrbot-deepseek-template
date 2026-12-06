# 识海网络修复（需要管理员，由同目录 修网络.bat 提权调用）
# 原则：先实测、后钉；真实 DNS 节点可用就不钉（实测钉住往往更慢，且 GitHub 会轮换节点）。
# 1) hosts：清掉历史垃圾记录，只在「DNS 节点确实不通、候选节点可用」时才写入，且必须 IP 在前、域名在后
# 2) DNS：只改默认路由所在那块网卡，已经是对的就不动
# 3) 验收：钉住的断言解析结果 == 钉住的 IP；没钉的走真实 DNS 单独探活
param(
    [switch]$DryRun
)

$ErrorActionPreference = 'Continue'
$hosts = 'C:\Windows\System32\drivers\etc\hosts'
$logPath = Join-Path $PSScriptRoot '修网络_日志.txt'
$dnsServer = '202.118.66.6'

function Say([string]$msg, [string]$level = 'INFO') {
    $line = '[' + (Get-Date -Format 'HH:mm:ss') + '][' + $level + '] ' + $msg
    Write-Host $line
    if (-not $DryRun) { Add-Content -LiteralPath $logPath -Value $line -Encoding UTF8 }
}

# 探活：指定 IP 打指定域名，看它到底给不给东西
# 2xx = 通；3xx 且跳回同一个域名 = 勉强算通；跳去别的域名（api 被甩到 github.com 首页）= 不通
function Probe([string]$name, [string]$ip) {
    if (-not $ip) { return [pscustomobject]@{ Ok = $false; Code = '000'; Note = '无 IP'; Loc = '' } }
    $out = & curl.exe -s -o NUL -m 10 -w '%{http_code}|%{redirect_url}' --resolve ($name + ':443:' + $ip) ('https://' + $name) 2>$null
    $parts = ([string]$out) -split '\|'
    $code = if ($parts.Count -ge 1 -and $parts[0]) { $parts[0] } else { '000' }
    $loc = if ($parts.Count -ge 2) { $parts[1] } else { '' }
    if ($code -match '^2') { return [pscustomobject]@{ Ok = $true;  Code = $code; Note = '直连通'; Loc = $loc } }
    if ($code -match '^3') {
        if ($loc -match ('^https?://' + [regex]::Escape($name) + '(/|$)')) {
            return [pscustomobject]@{ Ok = $true; Code = $code; Note = '3xx 同域'; Loc = $loc }
        }
        return [pscustomobject]@{ Ok = $false; Code = $code; Note = ('3xx 跳到 ' + $loc); Loc = $loc }
    }
    return [pscustomobject]@{ Ok = $false; Code = $code; Note = '连不上'; Loc = $loc }
}

# 直接问校园 DNS，绕开现有 hosts 记录
function DnsLookup([string]$name) {
    $r = Resolve-DnsName -Name $name -Server $dnsServer -Type A -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress } | Select-Object -First 1
    if ($r) { return $r.IPAddress }
    return $null
}

if (-not $DryRun) {
    Set-Content -LiteralPath $logPath -Value ('识海网络修复 ' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')) -Encoding UTF8
}

Say ''
Say '== 识海网络修复 =='
if ($DryRun) { Say '模式：演练（不写 hosts、不改 DNS）' } else { Say '模式：实际修复' }
Say ''

# ---------- 1. hosts ----------
$targets = @(
    [pscustomobject]@{ Name = 'github.com';     Fallbacks = @('20.205.243.166') }
    [pscustomobject]@{ Name = 'api.github.com'; Fallbacks = @('20.205.243.168', '20.205.243.166') }
)

# 需要清掉的旧记录：写反的、重复的、上一版留下的注释和块标记
$junkPatterns = @(
    '^\s*#\s*>>>\s*github pinned',
    '^\s*#\s*<<<\s*github pinned',
    '^\s*#\s*github pinned',
    '^\s*github\.com\s+[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+',
    '^\s*api\.github\.com\s+[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+',
    '^\s*[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+\s+github\.com(\s|$)',
    '^\s*[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+\s+api\.github\.com(\s|$)'
)
function Test-IsJunk([string]$line) {
    foreach ($p in $junkPatterns) { if ($line -match $p) { return $true } }
    return $false
}

if (-not (Test-Path -LiteralPath $hosts)) {
    Say ('找不到 hosts：' + $hosts) 'FAIL'
    exit 1
}

$existing = @(Get-Content -LiteralPath $hosts)
$kept = @($existing | Where-Object { -not (Test-IsJunk $_) })
$removed = $existing.Count - $kept.Count
while ($kept.Count -gt 0 -and $kept[$kept.Count - 1].Trim() -eq '') {
    $kept = @($kept | Select-Object -First ($kept.Count - 1))
}
Say ('[1/3] hosts 原有 ' + $existing.Count + ' 行，清掉 ' + $removed + ' 行旧记录')

# 先看真实 DNS 给哪个节点、那个节点到底通不通
$pins = @()
$unreachable = @()
foreach ($t in $targets) {
    $dnsIp = DnsLookup $t.Name
    $p = Probe $t.Name $dnsIp
    if ($p.Ok) {
        Say ('      真实 DNS ' + $t.Name + ' -> ' + $dnsIp + '  HTTP ' + $p.Code + '（' + $p.Note + '）可用，不钉')
        continue
    }
    Say ('      真实 DNS ' + $t.Name + ' -> ' + $dnsIp + '  HTTP ' + $p.Code + '（' + $p.Note + '），试候选节点')
    $picked = $false
    foreach ($ip in $t.Fallbacks) {
        $c = Probe $t.Name $ip
        if ($c.Ok) {
            Say ('        候选 ' + $ip + '  HTTP ' + $c.Code + '（' + $c.Note + '）→ 钉这条')
            $pins += [pscustomobject]@{ Name = $t.Name; Ip = $ip }
            $picked = $true
            break
        }
        Say ('        候选 ' + $ip + '  HTTP ' + $c.Code + '（' + $c.Note + '）→ 放弃') 'WARN'
    }
    if (-not $picked) {
        $unreachable += $t.Name
        Say ('        ' + $t.Name + '：DNS 与候选节点都不通，不写 hosts（不拿错 IP 伪装可用）') 'FAIL'
    }
}

$newLines = @($kept)
if ($pins.Count -gt 0) {
    $newLines += ''
    $newLines += ('# >>> github pinned (shihai) ' + (Get-Date -Format 'yyyy-MM-dd'))
    foreach ($g in $pins) { $newLines += ($g.Ip + ' ' + $g.Name) }
    $newLines += '# <<< github pinned (shihai)'
}

$collapse = @()
foreach ($l in $newLines) {
    if ($l.Trim() -eq '' -and $collapse.Count -gt 0 -and $collapse[$collapse.Count - 1].Trim() -eq '') { continue }
    $collapse += $l
}
$changed = -not ((($collapse -join "`n").Trim()) -eq ((($existing -join "`n")).Trim()))

if ($DryRun) {
    if ($pins.Count -eq 0) {
        Say '      演练：不需要钉任何节点，hosts 只做清理'
    } else {
        Say ('      演练：本应写入 ' + $pins.Count + ' 条固定记录（未写入）')
    }
    if ($changed) { Say '      演练：hosts 内容会变化（实际运行时才写盘）' }
} else {
    try {
        if (-not (Test-Path -LiteralPath ($hosts + '.bak_shihai'))) {
            Copy-Item -LiteralPath $hosts -Destination ($hosts + '.bak_shihai') -Force -ErrorAction Stop
            Say '      首次备份 -> hosts.bak_shihai'
        }
        Copy-Item -LiteralPath $hosts -Destination ($hosts + '.bak_shihai.last') -Force -ErrorAction Stop
        if ($changed) {
            $enc = New-Object System.Text.UTF8Encoding($false)
            [IO.File]::WriteAllText($hosts, (($collapse -join "`r`n") + "`r`n"), $enc)
            $what = if ($pins.Count -gt 0) { '固定 ' + $pins.Count + ' 条（' + (($pins | ForEach-Object { $_.Name }) -join ' / ') + '）' } else { '无固定条目' }
            Say ('      hosts 已重写：' + $what)
        } else {
            Say '      hosts 内容没有变化，不写盘'
        }
    } catch {
        Say ('      hosts 写入失败：' + $_.Exception.Message) 'FAIL'
        Say '      提示：需要管理员权限；若被安全软件锁定，请先解除对 hosts 的保护。' 'FAIL'
    }
}

# ---------- 2. DNS ----------
Say ''
if ($DryRun) {
    Say '[2/3] DNS：演练模式，跳过'
} else {
    try {
        $route = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue |
            Sort-Object RouteMetric | Select-Object -First 1
        if (-not $route) { throw '没有找到默认路由，无法判断当前上网网卡' }
        $nic = Get-NetAdapter -InterfaceIndex $route.InterfaceIndex -ErrorAction Stop
        $old = (Get-DnsClientServerAddress -InterfaceIndex $route.InterfaceIndex -AddressFamily IPv4).ServerAddresses
        $oldText = if ($old) { ($old -join ', ') } else { '（自动获取）' }
        Say ('[2/3] 当前上网网卡：' + $nic.Name + '（' + $nic.InterfaceDescription + '），原 DNS：' + $oldText)
        if ($old -contains $dnsServer) {
            Say ('      已经是 ' + $dnsServer + '，不改')
        } else {
            Set-DnsClientServerAddress -InterfaceIndex $route.InterfaceIndex -ServerAddresses @($dnsServer) -ErrorAction Stop
            Say ('      已改为 ' + $dnsServer)
            Say ('      还原方法：Set-DnsClientServerAddress -InterfaceIndex ' + $route.InterfaceIndex + ' -ResetServerAddresses')
            Say '      注意：202.118.66.6 是校内 DNS，离开校园网（家里/热点）需要还原。'
        }
    } catch {
        Say ('      DNS 修改失败：' + $_.Exception.Message) 'WARN'
    }
}

# ---------- 3. 清缓存 + 验收 ----------
Say ''
Say '[3/3] 清 DNS 缓存'
& ipconfig /flushdns | Out-Null
Say '      已清空'

if ($DryRun) { Say ''; Say '演练结束（磁盘和 DNS 都没有被改动）。'; exit 0 }

Say ''
Say '== 验收 =='
$failCount = 0
foreach ($g in $pins) {
    $addrs = @([System.Net.Dns]::GetHostAddresses($g.Name) | ForEach-Object { $_.IPAddressToString })
    if ($addrs -contains $g.Ip) {
        Say ('  hosts 生效  ' + $g.Name + ' -> ' + ($addrs -join ', '))
    } else {
        Say ('  hosts 未生效  ' + $g.Name + ' -> ' + ($addrs -join ', ') + '（期望 ' + $g.Ip + '）') 'FAIL'
        $failCount++
    }
}
$pinnedNames = @($pins | ForEach-Object { $_.Name })
foreach ($t in ($targets | Where-Object { $pinnedNames -notcontains $_.Name })) {
    $ip = DnsLookup $t.Name
    $r = Probe $t.Name $ip
    if ($r.Ok) { Say ('  走 DNS  ' + $t.Name + ' -> ' + $ip + '  可用（' + $r.Note + '）') 'OK' }
    else {
        Say ('  走 DNS  ' + $t.Name + ' -> ' + $ip + '  不可用（' + $r.Note + '）') 'FAIL'
        $failCount++
    }
}
& curl.exe -s -o NUL -m 12 -w "  github 首页: HTTP %{http_code}  %{time_total}s  ip=%{remote_ip}`n" https://github.com
Say ('  日志：' + $logPath)

Say ''
if ($failCount -gt 0) {
    Say ($failCount + ' 项没通，看上面标 FAIL 的行。') 'FAIL'
} else {
    Say 'GitHub 各入口均可访问。' 'OK'
}
if ($unreachable.Count -gt 0) {
    Say ('当前网络无法访问：' + ($unreachable -join '、') + '。这是链路问题，hosts 修不了；要 API 就得走代理或换网络。') 'WARN'
}
Say '钉住只在「DNS 节点确实挂了」时启用，重跑本脚本会重新实测。'
Say ''
