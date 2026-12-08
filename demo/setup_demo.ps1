<#
.SYNOPSIS
    识海 Demo 一键部署：从零到"在浏览器里和她说上话"。

.DESCRIPTION
    做四件事：初始化一个干净的 AstrBot runtime、装上识海 Demo 插件、
    生成最小可用配置（模型 key 只写进本机 runtime）、复制离线管理面板。
    不碰现有 data/ 与任何正在跑的服务。

.EXAMPLE
    pwsh -File .\setup_demo.ps1
    pwsh -File .\setup_demo.ps1 -ApiKey sk-xxxx -Start
#>
[CmdletBinding()]
param(
    [string]$RuntimeRoot,                                    # 默认 <仓库>/qqbot_runtime
    [string]$ApiKey,                                         # 不给就交互输入
    [string]$ApiBase = 'https://api.deepseek.com/v1',
    [string]$Model   = 'deepseek-chat',
    [int]$Port       = 6200,                                 # 管理面板 + 聊天页端口
    [string]$DashboardDist,                                  # 离线面板目录，默认用仓库 data/dist
    [switch]$Force,                                          # 覆盖已存在的 cmd_config.json
    [switch]$Start                                           # 部署完直接启动
)

$ErrorActionPreference = 'Stop'
$RepoRoot  = Split-Path -Parent $PSScriptRoot
if (-not $RuntimeRoot) { $RuntimeRoot = Join-Path $RepoRoot 'qqbot_runtime' }
$PluginSrc = Join-Path $PSScriptRoot 'astrbot_plugin_shihai_demo'
$PluginDst = Join-Path $RuntimeRoot 'data\plugins\astrbot_plugin_shihai_demo'
$CfgPath   = Join-Path $RuntimeRoot 'data\cmd_config.json'
$TplPath   = Join-Path $PSScriptRoot 'config.template.json'

function Say([string]$n, [string]$t) { Write-Host "`n[$n/5] $t" -ForegroundColor Cyan }
function Ok([string]$t)  { Write-Host "      $t" -ForegroundColor DarkGray }
function Warn([string]$t){ Write-Host "      $t" -ForegroundColor Yellow }

# ---------------------------------------------------------------- 1/5 环境
Say 1 '检查 Python 与 AstrBot'
$astrbot = (Get-Command astrbot.exe -ErrorAction SilentlyContinue).Source
if (-not $astrbot) {
    $cand = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\Scripts\astrbot.exe'
    if (Test-Path -LiteralPath $cand) { $astrbot = $cand }
}
if (-not $astrbot) {
    Warn '没找到 astrbot 命令。先安装，再回来跑这个脚本：'
    Write-Host '        python -m pip install astrbot' -ForegroundColor White
    exit 1
}
Ok "AstrBot CLI: $astrbot"

# ---------------------------------------------------------------- 2/5 runtime
Say 2 "初始化 runtime：$RuntimeRoot"
New-Item -ItemType Directory -Force -Path $RuntimeRoot | Out-Null
if (Test-Path -LiteralPath (Join-Path $RuntimeRoot '.astrbot')) {
    Ok '已初始化，跳过'
} else {
    Push-Location $RuntimeRoot
    try {
        # init 是交互式的：先回车确认目录，管理面板选 n（面板改用下面的离线 dist，不走网络下载）
        $null = "`n" + "n`n" + "n`n" | & $astrbot init 2>&1
    } catch {
        Warn "init 抛错（通常是面板下载那步），继续检查基础结构"
    } finally {
        Pop-Location
    }
    if (-not (Test-Path -LiteralPath (Join-Path $RuntimeRoot '.astrbot'))) {
        New-Item -ItemType Directory -Force -Path (Join-Path $RuntimeRoot 'data') | Out-Null
        Set-Content -LiteralPath (Join-Path $RuntimeRoot '.astrbot') -Value '{}' -Encoding utf8
        Warn 'init 没留下标记文件，已手工补基础结构'
    } else {
        Ok 'runtime 结构已建立'
    }
}

# ---------------------------------------------------------------- 3/5 插件
Say 3 '安装识海 Demo 插件'
if (-not (Test-Path -LiteralPath $PluginSrc)) { throw "插件源不存在：$PluginSrc" }
$n = 0
Get-ChildItem -LiteralPath $PluginSrc -Recurse -File |
    Where-Object { $_.FullName -notmatch '__pycache__|[\\/]\.git[\\/]|\.pyc$' } |
    ForEach-Object {
        $rel = $_.FullName.Substring($PluginSrc.Length).TrimStart('\', '/')
        $dst = Join-Path $PluginDst $rel
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
        Copy-Item -LiteralPath $_.FullName -Destination $dst -Force
        $n++
    }
Ok "复制 $n 个文件 → data\plugins\astrbot_plugin_shihai_demo"

# ---------------------------------------------------------------- 4/5 配置
Say 4 '生成配置（key 只落在本机 runtime，不进 git）'
$dashPwd = $null
if ((Test-Path -LiteralPath $CfgPath) -and -not $Force) {
    Ok 'cmd_config.json 已存在，保留原样（要重建加 -Force）'
} else {
    if (-not $ApiKey) {
        Write-Host '      粘贴模型 API Key（回车结束，只写进这台机器）：' -ForegroundColor White
        $ApiKey = Read-Host '      API Key'
    }
    if (-not $ApiKey) { throw '没有 API Key，无法生成可用配置' }
    $chars = (48..57) + (65..90) + (97..122)
    $dashPwd = -join ($chars | Get-Random -Count 18 | ForEach-Object { [char]$_ })
    $jwt     = -join ($chars | Get-Random -Count 40 | ForEach-Object { [char]$_ })
    $tpl = Get-Content -LiteralPath $TplPath -Raw -Encoding UTF8
    $tpl = $tpl.Replace('{{API_KEY}}', $ApiKey).
                Replace('{{API_BASE}}', $ApiBase).
                Replace('{{MODEL}}', $Model).
                Replace('{{DASHBOARD_PASSWORD}}', $dashPwd).
                Replace('{{JWT_SECRET}}', $jwt).
                Replace('{{DASHBOARD_PORT}}', [string]$Port)
    Set-Content -LiteralPath $CfgPath -Value $tpl -Encoding utf8 -NoNewline
    Ok "已写 $CfgPath"
    Ok "模型：$Model @ $ApiBase"
}

# ---------------------------------------------------------------- 5/5 面板
Say 5 '准备管理面板（聊天页）'
$distDst = Join-Path $RuntimeRoot 'data\dist'
if (Test-Path -LiteralPath $distDst) {
    Ok '面板已存在，跳过'
} else {
    $distSrc = $null
    if ($DashboardDist -and (Test-Path -LiteralPath $DashboardDist)) { $distSrc = $DashboardDist }
    elseif (Test-Path -LiteralPath (Join-Path $RepoRoot 'data\dist')) { $distSrc = Join-Path $RepoRoot 'data\dist' }
    if ($distSrc) {
        Copy-Item -LiteralPath $distSrc -Destination $distDst -Recurse -Force
        Ok "面板已从本地复制（离线，不用下载）"
    } else {
        Warn '没有可用的面板文件：聊天页会打不开，只能走 API。'
        Warn '可加 -DashboardDist <面板目录> 指定一份 dist。'
    }
}

# ---------------------------------------------------------------- 收尾
$runCmd = "& `"$astrbot`" run -p $Port"
Write-Host "`n完成。" -ForegroundColor Green
Write-Host "下一步：" -ForegroundColor Cyan
Write-Host "  cd `"$RuntimeRoot`"" -ForegroundColor White
Write-Host "  $runCmd" -ForegroundColor White
if ($dashPwd) {
    Write-Host "  浏览器打开 http://127.0.0.1:$Port  账号 admin  密码 $dashPwd" -ForegroundColor White
    Warn "密码只显示这一次，建议记下来。"
} else {
    Write-Host "  浏览器打开 http://127.0.0.1:$Port （账号密码见既有的 cmd_config.json）" -ForegroundColor White
}

if ($Start) {
    Write-Host "`n启动中，Ctrl+C 结束…" -ForegroundColor Cyan
    Push-Location $RuntimeRoot
    try { & $astrbot run -p $Port } finally { Pop-Location }
}
