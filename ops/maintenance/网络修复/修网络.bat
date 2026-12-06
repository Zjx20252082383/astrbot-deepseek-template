@echo off
setlocal
chcp 65001 >nul
title 识海网络修复
cd /d "%~dp0"

net session >nul 2>&1
if errorlevel 1 (
    echo 需要管理员权限，正在请求提权，请在弹窗里点"是"...
    powershell -NoProfile -Command "try { Start-Process -FilePath '%~f0' -Verb RunAs -ErrorAction Stop } catch { exit 1 }"
    if errorlevel 1 (
        echo.
        echo 提权失败或被你取消了。
        echo 请手动操作：右键本文件 -^> 以管理员身份运行
        pause
    )
    exit /b
)

echo 已获得管理员权限，开始修复...
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0fix_network.ps1"
echo.
echo 日志：%~dp0修网络_日志.txt
pause
exit /b
