<#
  打识海 APK。

  仓库在中文目录（deepseek接QQ小号）里，Flutter 在非 ASCII 路径下会坏两处：
  AOT snapshotter 读不到 app.dill；ephemeral 的插件软链建不起来。
  后者更阴——整份 assets/flutter_assets 会从包里消失，图标字体和开屏立绘
  全都不在，装上就是一片空白方块。所以这里先镜像到纯英文目录再编。
#>
param(
    [string]$OutDir   = "C:\Users\zjx\shihai_out",
    [string]$BuildDir = "C:\Users\zjx\shihai_build\flutter_client"
)

$repo = Split-Path -Parent $PSScriptRoot
$src  = Join-Path $repo "src\clients\flutter_client"
if (-not (Test-Path (Join-Path $src "pubspec.yaml"))) {
    throw "找不到 Flutter 工程：$src"
}

robocopy $src $BuildDir /MIR /XD build .dart_tool .gradle ephemeral /NFL /NDL /NP /NJS | Out-Null

Push-Location $BuildDir
try {
    flutter pub get
    flutter build apk --release
} finally {
    Pop-Location
}

$apk = Join-Path $BuildDir "build\app\outputs\flutter-apk\app-release.apk"
if (-not (Test-Path $apk)) { throw "没编出 APK：$apk" }

# 资源有没有真进包：flutter_assets 少于 10 条基本就是坏包，别拿出去装。
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [System.IO.Compression.ZipFile]::OpenRead($apk)
try {
    $n = ($zip.Entries | Where-Object { $_.FullName -like "assets/flutter_assets/*" }).Count
} finally { $zip.Dispose() }
if ($n -lt 10) { throw "资源没进包（flutter_assets 只有 $n 条），别装这个包" }

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$to = Join-Path $OutDir ("识海-" + (Get-Date -Format "yyyyMMdd-HHmm") + ".apk")
Copy-Item -LiteralPath $apk -Destination $to -Force
$mb = [math]::Round((Get-Item $to).Length / 1MB, 1)
Write-Host "APK: $to ($mb MB, flutter_assets $n 条)"
