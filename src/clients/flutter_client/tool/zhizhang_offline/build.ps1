# Run with PowerShell 7. Requires cached Flutter and Gradle dependencies.
[CmdletBinding()]
param([string]$WorkRoot = [IO.Path]::GetTempPath())
$ErrorActionPreference = 'Stop'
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
    Copy-Item -LiteralPath "$PSScriptRoot/MainActivity.kt" -Destination "$stage/$kotlin/"
    Copy-Item -LiteralPath "$PSScriptRoot/AndroidManifest.xml" -Destination "$stage/android/app/src/main/"
    $gradle = Get-Content -Raw -LiteralPath 'android/app/build.gradle.kts'
    $original = 'applicationId = "com.example.shihai_client"'
    if (!$gradle.Contains($original)) { throw 'Check the base application ID before building.' }
    $gradle.Replace($original, 'applicationId = "com.example.shihai_client.zhizhang.offline"') |
        Set-Content -LiteralPath "$stage/android/app/build.gradle.kts" -Encoding utf8NoBOM
    Set-Location -LiteralPath $stage
    flutter pub get --offline --enforce-lockfile
    if ($LASTEXITCODE) { throw 'Flutter dependency check failed.' }
    Set-Location -LiteralPath "$stage/android"
    .\gradlew.bat --offline :app:assembleRelease '-Ptarget=lib/main_zhizhang.dart' --quiet
    if ($LASTEXITCODE) { throw 'Android build failed.' }
    $out = New-Item -ItemType Directory -Force -Path "$client/build/zhizhang"
    Copy-Item -LiteralPath "$stage/build/app/outputs/flutter-apk/app-release.apk" -Destination "$($out.FullName)/zhizhang-offline.apk"
    Get-Item -LiteralPath "$($out.FullName)/zhizhang-offline.apk"
} finally {
    Pop-Location
}
