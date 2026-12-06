# 插件代码同步：plugins/（唯一源码，git 跟踪） <-> data/plugins/（运行副本，AstrBot 实际加载）
#
# 合规约定（见 docs/文件结构与部署规范.md）：
#   1) 只改 plugins/，运行副本一律通过本脚本 deploy 生成，禁止手改 data/plugins；
#   2) 万一热修落在运行副本，用 import 回灌源码，再 commit；
#   3) check 用于随时证明两边一致，退出码非 0 表示漂移。
#
# 用法：
#   .\tools\plugins_sync.ps1 -Mode check            # 只报告，不改任何文件（默认）
#   .\tools\plugins_sync.ps1 -Mode deploy -Apply    # 源码 -> 运行（先备份运行副本）
#   .\tools\plugins_sync.ps1 -Mode import -Apply    # 运行 -> 源码（先备份源码）
#   .\tools\plugins_sync.ps1 -Mode check -All       # 覆盖 plugins/ 下全部插件（含第三方）
#
param(
    [ValidateSet("check", "deploy", "import")]
    [string]$Mode = "check",

    [string[]]$Plugins = @(
        "astrbot_plugin_shihai",
        "astrbot_plugin_shihai_behavior",
        "astrbot_plugin_shihai_guard",
        "astrbot_plugin_shihai_psyche",
        "astrbot_plugin_shihai_sms",
        "astrbot_plugin_shihai_tools"
    ),

    [switch]$All,
    [switch]$Apply,

    # 不参与同步的例外（按文件名通配）：
    #   _conf_schema.json —— 公开仓库里是脱敏版（default 的 QQ 号已抹空），
    #                      不能拿运行副本的真实值去覆盖仓库，反之也不部署；
    #   relationship.py   —— 运行版引擎已移除关系子系统，这个模块当前无人 import，
    #                      仅作历史实现留在仓库，不属于运行集。
    [string[]]$Except = @("_conf_schema.json", "relationship.py")
)

$ErrorAction = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$source = Join-Path $root "plugins"
$target = Join-Path $root "data\plugins"

if ($All) {
    $Plugins = @(Get-ChildItem $source -Directory |
        Where-Object { $_.Name -like "astrbot_plugin_*" } | ForEach-Object { $_.Name })
}

# 只同步源码类文件；运行产物一律跳过
$exts = @(".py", ".json", ".html", ".css", ".js", ".md", ".txt", ".yaml", ".yml")
$exclude = "__pycache__|\.pyc$|\.bak|voice_archive|voice_cache|\\stickers\\|data\\cmd_config\.json"

function Test-Excepted([string]$name, [string[]]$patterns) {
    foreach ($pat in $patterns) { if ($name -like $pat) { return $true } }
    return $false
}

function Get-CodeFiles([string]$dir, [string[]]$except) {
    if (-not (Test-Path -LiteralPath $dir)) { return @() }
    Get-ChildItem $dir -Recurse -File -ErrorAction SilentlyContinue |
        Where-Object {
            $exts -contains $_.Extension.ToLower() -and
            $_.FullName -notmatch $exclude -and
            -not (Test-Excepted $_.Name $except)
        }
}

function Compare-Trees([string]$from, [string]$to, [string[]]$names, [string[]]$except) {
    $rows = @()
    foreach ($p in $names) {
        $fdir = Join-Path $from $p
        $tdir = Join-Path $to $p
        $fm = @{}
        Get-CodeFiles $fdir $except | ForEach-Object { $fm[$_.FullName.Substring($fdir.Length)] = $_ }
        $tm = @{}
        Get-CodeFiles $tdir $except | ForEach-Object { $tm[$_.FullName.Substring($tdir.Length)] = $_ }

        foreach ($k in $fm.Keys) {
            if (-not $tm.ContainsKey($k)) {
                $rows += [pscustomobject]@{ plugin = $p; rel = $k; state = "only-in-$([IO.Path]::GetFileName($from))" }
            }
            elseif ((Get-FileHash $fm[$k].FullName).Hash -ne (Get-FileHash $tm[$k].FullName).Hash) {
                $rows += [pscustomobject]@{
                    plugin = $p; rel = $k; state = "diff"
                    newer  = if ($fm[$k].LastWriteTime -gt $tm[$k].LastWriteTime) { "src" } else { "run" }
                }
            }
        }
        foreach ($k in $tm.Keys) {
            if (-not $fm.ContainsKey($k)) {
                $rows += [pscustomobject]@{ plugin = $p; rel = $k; state = "only-in-$([IO.Path]::GetFileName($to))" }
            }
        }
    }
    return $rows
}

function Backup-Tree([string]$dir, [string[]]$names, [string]$tag) {
    $stamp = Get-Date -Format "yyyyMMdd_HHmmss"
    $dest = Join-Path $root "backups\plugins_$($tag)_$stamp"
    New-Item -ItemType Directory -Force -Path $dest | Out-Null
    foreach ($p in $names) {
        $from = Join-Path $dir $p
        if (-not (Test-Path -LiteralPath $from)) { continue }
        $to = Join-Path $dest $p
        Copy-Item -LiteralPath $from -Destination $to -Recurse -Force
    }
    Write-Output "备份 -> $dest"
}

function Copy-CodeTree([string]$from, [string]$to, [string[]]$names, [string[]]$except) {
    $n = 0
    foreach ($p in $names) {
        $fdir = Join-Path $from $p
        if (-not (Test-Path -LiteralPath $fdir)) { Write-Warning "跳过（不存在）: $fdir"; continue }
        Get-CodeFiles $fdir $except | ForEach-Object {
            $rel = $_.FullName.Substring($fdir.Length).TrimStart("\")
            $dstDir = Join-Path (Join-Path $to $p) (Split-Path $rel -Parent)
            if (-not (Test-Path -LiteralPath $dstDir)) { New-Item -ItemType Directory -Force -Path $dstDir | Out-Null }
            Copy-Item -LiteralPath $_.FullName -Destination (Join-Path (Join-Path $to $p) $rel) -Force
            $n++
        }
    }
    Write-Output "复制文件数: $n"
}

Write-Output "源码: $source"
Write-Output "运行: $target"
Write-Output "模式: $Mode $(if (-not $Apply -and $Mode -ne 'check') { '(dry-run，加 -Apply 才真正改)' })"
Write-Output "插件: $($Plugins -join ', ')"

$diff = Compare-Trees $source $target $Plugins $Except
if ($diff.Count -eq 0) {
    Write-Output "[OK] 两边一致，无漂移（例外未参与: $($Except -join ', ')）"
    exit 0
}

$diff | Sort-Object plugin, rel | Format-Table plugin, rel, state, newer -AutoSize

switch ($Mode) {
    "check" {
        Write-Output "[DRIFT] $($diff.Count) 项差异（例外未参与: $($Except -join ', ')）"
        exit 1
    }
    "deploy" {
        if (-not $Apply) { Write-Output "[DRY] 将备份运行副本并把 $($diff.Count) 项差异按 源码 -> 运行 覆盖"; exit 0 }
        Backup-Tree $target $Plugins "deploy_target"
        Copy-CodeTree $source $target $Plugins $Except
        $after = Compare-Trees $source $target $Plugins $Except
        Write-Output $(if ($after.Count -eq 0) { "[OK] deploy 后两边一致（需重启 AstrBot 生效）" } else { "[FAIL] 仍有 $($after.Count) 项差异" })
        exit $(if ($after.Count -eq 0) { 0 } else { 2 })
    }
    "import" {
        if (-not $Apply) { Write-Output "[DRY] 将备份源码并把 $($diff.Count) 项差异按 运行 -> 源码 回灌"; exit 0 }
        Backup-Tree $source $Plugins "import_source"
        Copy-CodeTree $target $source $Plugins $Except
        $after = Compare-Trees $source $target $Plugins $Except
        Write-Output $(if ($after.Count -eq 0) { "[OK] import 后两边一致（记得 git add/commit）" } else { "[WARN] 仍有 $($after.Count) 项差异（多为源码独有文件，未删除）" })
        exit 0
    }
}
