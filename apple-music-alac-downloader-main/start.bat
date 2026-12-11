@echo off
chcp 936 >nul 2>nul
title Apple Music ALAC Downloader (Android Studio AVD)

rem ===================================================================
rem  换电脑只要改下面这两行
rem ===================================================================
rem Android SDK 里的 emulator 路径
set "EMULATOR=D:\AndroidStudio\SDK\emulator\emulator.exe"
rem AVD 名字（Android Studio 里那个虚拟设备名）
set "AVD_NAME=AppleMusic"

rem ===================================================================
rem  以下不用改
rem ===================================================================
set "REPO=D:\Music\apple-music-alac-downloader-main"
set "PORT_FRIDA=27042"
set "PORT_AGENT=10020"
set "AMDL_POST_PY=E:\LRCGen\venv\Scripts\python.exe"
set "AMDL_POST_SCRIPT=D:\Music\TTML\tool\post_hook.py"

rem ---- optional overrides from D:\Music\TTML\tool\config.yaml ----
set "AMDL_ENV_PY=E:\LRCGen\venv\Scripts\python.exe"
set "AMDL_ENV_SCRIPT=D:\Music\TTML\tool\amdl_env.py"
if exist "%AMDL_ENV_PY%" if exist "%AMDL_ENV_SCRIPT%" (
  "%AMDL_ENV_PY%" "%AMDL_ENV_SCRIPT%" "D:\Music\TTML\tool\config.yaml" --bat "%TEMP%\amdl_env.bat"
  if exist "%TEMP%\amdl_env.bat" call "%TEMP%\amdl_env.bat"
)

set "ADB=%REPO%\platform-tools\adb.exe"
set "FRIDA_SERVER=%REPO%\platform-tools\frida-server"
rem To use the old inline Apple Music lyrics fetch instead:
rem set "AMDL_LEGACY_LYRICS=1"

echo ==============================================
echo    Apple Music ALAC Downloader  (AVD)
echo ==============================================
echo.

if not exist "%ADB%" (
    echo [错误] 找不到 adb: %ADB%
    pause
    exit /b 1
)

rem ------------------------------------------------------------------
echo [1/7] 检查模拟器...
"%ADB%" start-server >nul 2>nul
timeout /t 3 /nobreak >nul
"%ADB%" devices | findstr "emulator-" >nul
if %errorlevel%==0 goto dev_ready

echo        未检测到模拟器，正在启动 %AVD_NAME% ...
start "" "%EMULATOR%" -avd "%AVD_NAME%" -no-snapshot-load -no-boot-anim
echo        等待设备上线...
:wait_dev
timeout /t 5 /nobreak >nul
"%ADB%" devices | findstr "emulator-" >nul
if %errorlevel% neq 0 goto wait_dev
goto dev_ready

:dev_ready
echo        设备已连接。

rem ------------------------------------------------------------------
echo [2/7] 等待 Android 启动完成...
:wait_boot
"%ADB%" -e shell getprop sys.boot_completed 2>nul | findstr "1" >nul
if %errorlevel% neq 0 (
    timeout /t 5 /nobreak >nul
    goto wait_boot
)
echo        Android 已就绪。
echo.

rem ------------------------------------------------------------------
echo [3/7] 获取 root...
"%ADB%" -e root 2>nul
timeout /t 4 /nobreak >nul
"%ADB%" -e wait-for-device 2>nul
echo        whoami = 
"%ADB%" -e shell whoami
echo.

rem ------------------------------------------------------------------
echo [4/7] 部署 frida-server...
"%ADB%" -e shell "test -f /data/local/tmp/frida-server" >nul 2>nul
if %errorlevel% neq 0 (
    echo        首次部署，推送 frida-server（约 106MB）...
    "%ADB%" -e push "%FRIDA_SERVER%" /data/local/tmp/frida-server
    "%ADB%" -e shell chmod 755 /data/local/tmp/frida-server
) else (
    echo        设备里已有 frida-server。
)
"%ADB%" -e shell "pkill -f frida-server" >nul 2>nul
timeout /t 2 /nobreak >nul
echo        后台启动 frida-server（必须 nohup，否则 shell 一断就死）...
"%ADB%" -e shell "nohup /data/local/tmp/frida-server >/dev/null 2>&1 &"
timeout /t 4 /nobreak >nul
"%ADB%" -e shell "ps -A | grep frida" 2>nul
echo.

rem ------------------------------------------------------------------
echo [5/7] 端口转发...
"%ADB%" -e forward tcp:%PORT_FRIDA% tcp:%PORT_FRIDA%
"%ADB%" -e forward tcp:%PORT_AGENT% tcp:%PORT_AGENT%
"%ADB%" -e forward --list
echo.

rem ------------------------------------------------------------------
echo [6/7] 注入 Frida Agent（新窗口）...
echo        注意：必须用 -H（remote 模式），不能用 -U
start "Frida-Agent" powershell -NoExit -Command "$host.UI.RawUI.WindowTitle='Frida Agent [不要关闭]'; cd '%REPO%'; frida -H 127.0.0.1:%PORT_FRIDA% -l agent.js -f com.apple.android.music"
echo.

rem ------------------------------------------------------------------
echo [7/7] 打开下载窗口...
start "" "https://music.apple.com/cn/home"
start "Download" powershell -NoExit -Command "$host.UI.RawUI.WindowTitle='Download'; cd '%REPO%'; Write-Host ''; Write-Host '========================================' -ForegroundColor Cyan; Write-Host ' 先等 Frida Agent 窗口出现 -^> 提示' -ForegroundColor Yellow; Write-Host ' 然后把 Apple Music 专辑/单曲链接粘进来回车，可连续粘贴' -ForegroundColor Yellow; Write-Host ' Ctrl+C 退出' -ForegroundColor DarkGray; Write-Host '========================================' -ForegroundColor Cyan; Write-Host ''; while ($true) { $url = Read-Host 'URL'; if (-not $url) { continue }; go run . $url }"
echo.

echo ==============================================
echo    全部就绪
echo    - AVD          : 运行中
echo    - frida-server : 后台运行
echo    - Frida Agent  : 等它出现 -^> 提示
echo    - Download     : 提示出现后粘贴链接回车
echo ==============================================
pause