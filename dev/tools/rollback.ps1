<#!
识海 回滚脚本

本机没有 bash，所以不是 rollback.sh 而是 rollback.ps1。
按批次把插件文件恢复到指定备份，默认只打印、不动手；加 -Apply 才真正覆盖。

用法：
    .\rollback.ps1                       # 默认 behavior 批次，dry-run
    .\rollback.ps1 -Batch behavior -Apply
    .\rollback.ps1 -Batch qband  -Apply  # 只关 Q 钳制/回漂，不动别的
    .\rollback.ps1 -Batch cache  -Stamp 20261117_083000 -Apply
    .\rollback.ps1 -Batch all    -Apply
    .\rollback.ps1 -Batch list           # 列出所有可用备份

批次含义：
    behavior  graph/intent/policy/main/urge/behaviors.json 恢复到"第一轮改动之前"
    qband     只把 Q 的钳制与回漂关掉（adapt.py 两处 + q_decay 失效化）
    cache     明早缓存线改动前的 main.py 备份（需 -Stamp 指定时间戳）
    all       behavior + qband + cache

安全约定：
    · 每次覆盖前，先把"当前文件"存成 <file>.pre_rollback_<时间戳>
    · 任何一步失败立刻停止，已恢复的文件在回执里列清
#>

[CmdletBinding()]
param(
    [ValidateSet('behavior', 'qband', 'cache', 'all', 'list')]
    [string]$Batch = 'behavior',

    # 指定备份时间戳（如 20261117_083000）。空 = 用脚本内登记的默认值
    [string]$Stamp = '',

    # 真正执行覆盖。不加本参数只打印计划
    [switch]$Apply
)

$ErrorActionPreference = 'Stop'
$ROOT = 'E:\Users\zjx\Desktop\deepseek接QQ小号'
$SH = Join-Path $ROOT 'data\plugins\astrbot_plugin_shihai'
$BH = Join-Path $ROOT 'data\plugins\astrbot_plugin_shihai_behavior'
$TS = Get-Date -Format 'yyyyMMdd_HHmmss'

function Say([string]$s) { Write-Host $s }

if ($Batch -eq 'list') {
    Say '=== 可用备份 ==='
    Get-ChildItem -LiteralPath (Join-Path $ROOT 'data\plugins') -Recurse -Filter '*.bak_*' |
        Sort-Object Name |
        ForEach-Object { '  {0,-62} {1,9} B' -f $_.Name, $_.Length }
    Say ''
    Say '=== 说明 ==='
    Say '  *.bak_<时间戳>_<用途>  任何回滚都可从这里按时间戳取'
    Say '  *.bak_<用途>            更早的手工备份（无时间戳）'
    exit 0
}

# ------------------------------------------------------------------ 批次定义
# behavior 用"最早的那一份"，即该文件被本轮改动之前的状态
$BEHAVIOR = @(
    @{ File = (Join-Path $SH 'mind\graph.py');   Bak = 'graph.py.bak_20261116_162746_narrow';   Note = '承诺正则（去"记得"的前一版）' }
    @{ File = (Join-Path $BH 'behavior\intent.py'); Bak = 'intent.py.bak_20261116_162848_hyst';   Note = '情绪档位（无滞回的前一版）' }
    @{ File = (Join-Path $SH 'mind\urge.py');    Bak = 'urge.py.bak_20261116_163408_dim';      Note = '冷战分支（无负性衰减的前一版）' }
    @{ File = (Join-Path $BH 'behavior\policy.py'); Bak = 'policy.py.bak_20261116_163006_warm'; Note = '打分（无 phi 热身/q 缩放的前一版）' }
    @{ File = (Join-Path $BH 'main.py');         Bak = 'main.py.bak_20261116_163029_restore';  Note = '主流程（无出场历史恢复的前一版）' }
    @{ File = (Join-Path $BH 'behaviors.json');  Bak = 'behaviors.json.bak_20261116_155101_promise'; Note = '配置（承诺跟进未重开的前一版）' }
)

# qband 是纯文本替换，不需要备份文件（本轮那两处是就地改的）
$QBAND = @(
    @{ File = (Join-Path $SH 'mind\adapt.py'); From = 'clamp(float(state.q_table[k]) * self.q_decay, -0.2, 0.2)'; To = 'clamp(float(state.q_table[k]) * self.q_decay, -1.0, 2.0)'; Note = '回漂钳制放回 ±1.0/2.0' }
    @{ File = (Join-Path $SH 'mind\adapt.py'); From = 'state.q_table[action] = clamp(cur + delta, -0.2, 0.2)'; To = 'state.q_table[action] = clamp(cur + delta, -1.0, 2.0)'; Note = '单次更新钳制放回 ±1.0/2.0' }
    @{ File = (Join-Path $SH 'mind\state.py'); From = 'self.q_table = {str(k): clamp(float(v), -0.2, 0.2)'; To = 'self.q_table = {str(k): clamp(float(v), -1.0, 2.0)'; Note = '加载钳制放回 ±1.0/2.0' }
    @{ File = (Join-Path $SH 'mind\adapt.py'); From = 'self.q_decay = clamp(float(q_decay), 0.5, 1.0)'; To = 'self.q_decay = 1.0  # rollback: 回漂失效（乘 1）'; Note = 'q_decay 失效化（等价于不回漂）' }
)

function Resolve-Bak([string]$dir, [string]$bak) {
    $p = Join-Path $dir $bak
    if (Test-Path -LiteralPath $p) { return $p }
    # 允许按用途后缀 + -Stamp 拼名字
    if ($Stamp -ne '') {
        $alt = $bak -replace '\.bak_[0-9]{8}_[0-9]{6}_', ".bak_${Stamp}_"
        $p2 = Join-Path $dir $alt
        if (Test-Path -LiteralPath $p2) { return $p2 }
    }
    return $null
}

function Do-FileRestore($items, [string]$label) {
    Say "--- $label ---"
    $done = @(); $miss = @()
    foreach ($it in $items) {
        $dir = Split-Path $it.File -Parent
        $src = Resolve-Bak $dir $it.Bak
        if (-not $src) {
            $miss += ('  MISS  {0}  ← 找不到 {1}' -f (Split-Path $it.File -Leaf), $it.Bak)
            continue
        }
        $name = Split-Path $it.File -Leaf
        Say ('  {0,-16} ← {1}' -f $name, (Split-Path $src -Leaf))
        Say ('                  ({0})' -f $it.Note)
        if ($Apply) {
            $snap = "$($it.File).pre_rollback_$TS"
            Copy-Item -LiteralPath $it.File -Destination $snap -Force
            Copy-Item -LiteralPath $src -Destination $it.File -Force
            $done += $name
        }
    }
    foreach ($m in $miss) { Say $m }
    return ,$done
}

function Do-TextRestore($items, [string]$label) {
    Say "--- $label ---"
    $done = @(); $miss = @()
    foreach ($it in $items) {
        $txt = Get-Content -LiteralPath $it.File -Raw -Encoding utf8
        if ($txt.Contains($it.From)) {
            Say ('  PATCH {0}: {1}' -f (Split-Path $it.File -Leaf), $it.Note)
            if ($Apply) {
                $snap = "$($it.File).pre_rollback_$TS"
                Copy-Item -LiteralPath $it.File -Destination $snap -Force
                $new = $txt.Replace($it.From, $it.To)
                [IO.File]::WriteAllText($it.File, $new, (New-Object Text.UTF8Encoding $false))
            }
            $done += (Split-Path $it.File -Leaf)
        }
        else {
            # 已经是回滚后的状态，或这处不存在
            if ($txt.Contains($it.To)) { Say ('  ALREADY {0}: {1}' -f (Split-Path $it.File -Leaf), $it.Note) }
            else { $miss += ('  MISS  {0}: 找不到目标片段' -f (Split-Path $it.File -Leaf)) }
        }
    }
    foreach ($m in $miss) { Say $m }
    return ,$done
}

Say '============================================================'
Say ('识海 回滚  批次={0}  模式={1}' -f $Batch, $(if ($Apply) { 'APPLY（会覆盖文件）' } else { 'DRY-RUN（只看不动）' }))
Say ('时间 {0}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))
Say '============================================================'

if (-not $Apply) { Say ''; Say '注意：当前是 DRY-RUN。确认无误后加 -Apply 才会真正覆盖。' }

$all = @()

if ($Batch -in @('behavior', 'all')) {
    Say ''
    $all += Do-FileRestore $BEHAVIOR 'behavior：六个文件恢复到本轮改动之前'
}
if ($Batch -in @('qband', 'all')) {
    Say ''
    $all += Do-TextRestore $QBAND 'qband：Q 的钳制与回漂关掉'
}
if ($Batch -in @('cache', 'all')) {
    Say ''
    $cacheBak = @(
        @{ File = (Join-Path $BH 'main.py'); Bak = 'main.py.bak_20261117_083000_cache'; Note = '缓存线改动前的 main.py（时间戳请用 -Stamp 指定）' }
    )
    $all += Do-FileRestore $cacheBak 'cache：缓存线恢复'
    if (-not (Resolve-Bak $BH 'main.py.bak_20261117_083000_cache')) {
        Say '  HINT  明早改缓存前请先执行：'
        Say '        Copy-Item -LiteralPath "<main.py>" -Destination "<main.py>.bak_$(Get-Date -Format yyyyMMdd_HHmmss)_cache"'
    }
}

Say ''
if ($Apply) {
    Say ('完成：{0} 个文件已覆盖，回滚前快照为 *.pre_rollback_{1}' -f $all.Count, $TS)
    Say '下一步：跑一遍 tools\selfcheck.py，退出码 0 才算回滚干净。'
}
else {
    Say 'DRY-RUN 结束，未改动任何文件。'
}
