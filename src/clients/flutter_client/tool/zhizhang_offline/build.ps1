# Run with PowerShell 7. Requires cached Flutter and Gradle dependencies.
[CmdletBinding()]
param([string]$WorkRoot = [IO.Path]::GetTempPath(), [switch]$Demo, [switch]$Phone, [string]$LiveCertificate)
$ErrorActionPreference = 'Stop'
if ($Phone -and $Demo) { throw 'Choose the Shihai phone build or the demo.' }
$defines = @()
if ($LiveCertificate) {
    if (!$Demo -and !$Phone) { throw 'Choose a demo or phone build for the certificate.' }
    $cert = Get-Content -LiteralPath $LiveCertificate -Raw
    if ($cert.Trim() -notmatch '^-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\r\n]+-----END CERTIFICATE-----$') {
        throw 'Provide one public PEM certificate only.'
    }
    $encoded = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes($cert))
    $defines = @('-Pdart-defines=' + [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("ZHIZHANG_CERT=$encoded")))
    if ($Phone) {
        $defines[0] += ',' + [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes('ZHIZHANG_SAMPLE_ONLY=true'))
    }
}
$client = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
# AOT builds can fail under non-ASCII paths. Never edit the original Android project.
$stage = Join-Path $WorkRoot ('zhizhang-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $stage | Out-Null
Write-Host "Build directory: $stage"
Push-Location $client
try {
    $kotlin = 'android/app/src/main/kotlin/com/example/shihai_client'
    New-Item -ItemType Directory -Path "$stage/$kotlin" | Out-Null
    foreach ($path in @('pubspec.yaml','pubspec.lock','assets','lib',
            'android/gradle','android/gradlew.bat','android/gradle.properties',
            'android/settings.gradle.kts','android/build.gradle.kts',
            'android/app/src/main/res',"$kotlin/BillBridge.kt")) {
        Copy-Item -LiteralPath $path -Destination "$stage/$path" -Recurse
    }
    if ($Phone) {
        Get-ChildItem -LiteralPath $kotlin -File -Filter '*.kt' |
            Copy-Item -Destination "$stage/$kotlin/" -Force
        Copy-Item -LiteralPath 'android/app/src/main/AndroidManifest.xml' -Destination "$stage/android/app/src/main/"
    } else {
        Copy-Item -LiteralPath "$PSScriptRoot/MainActivity.kt" -Destination "$stage/$kotlin/"
        Copy-Item -LiteralPath "$PSScriptRoot/AndroidManifest.xml" -Destination "$stage/android/app/src/main/"
    }
    $gradle = Get-Content -Raw -LiteralPath 'android/app/build.gradle.kts'
    $original = 'applicationId = "com.example.shihai_client"'
    if (!$gradle.Contains($original)) { throw 'Check the base application ID before building.' }
    $variant = if ($Phone) { 'phone' } elseif ($LiveCertificate) { 'live' } elseif ($Demo) { 'demo' } else { 'offline' }
    $target = if ($Phone) { 'lib/main.dart' } elseif ($Demo) { 'lib/main_zhizhang_demo.dart' } else { 'lib/main_zhizhang.dart' }
    if ($Demo) {
        $manifest = "$stage/android/app/src/main/AndroidManifest.xml"
        $xml = (Get-Content -LiteralPath $manifest -Raw).Replace('知帐离线核验', '知帐合成演示')
        if ($LiveCertificate) {
            $xml = $xml.Replace('知帐合成演示','知帐 · 大肥鱼').Replace(' tools:node="remove"', '')
        }
        Set-Content -LiteralPath $manifest -Value $xml -Encoding utf8NoBOM
    }
    $gradle.Replace($original, ('applicationId = "com.example.shihai_client.zhizhang.' + $variant + '"')) |
        Set-Content -LiteralPath "$stage/android/app/build.gradle.kts" -Encoding utf8NoBOM
    Set-Location -LiteralPath $stage
    flutter pub get --offline --enforce-lockfile
    if ($LASTEXITCODE) { throw 'Flutter dependency check failed.' }
    Set-Location -LiteralPath "$stage/android"
    .\gradlew.bat --offline :app:assembleRelease "-Ptarget=$target" @defines --quiet
    if ($LASTEXITCODE) { throw 'Android build failed.' }
    $out = New-Item -ItemType Directory -Force -Path "$client/build/zhizhang"
    Copy-Item -LiteralPath "$stage/build/app/outputs/flutter-apk/app-release.apk" -Destination "$($out.FullName)/zhizhang-$variant.apk"
    Get-Item -LiteralPath "$($out.FullName)/zhizhang-$variant.apk"
} finally {
    Pop-Location
}
