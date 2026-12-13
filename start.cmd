@echo off
setlocal
chcp 65001 >nul
set "launcher=py -3.13"
%launcher% -V >nul 2>&1 && goto run
set "launcher=python"
%launcher% -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && goto run
echo Please install Python 3.13 and enable the Python launcher or PATH.
goto failed

:run
set "IMAGE_LIBRARY_LOCAL_DATA="
set "storage=%LOCALAPPDATA%\image-library"
if exist "%~dp0local-data.txt" (
    for %%D in ("%~dp0..\data") do set "IMAGE_LIBRARY_LOCAL_DATA=%%~fD"
)
if defined IMAGE_LIBRARY_LOCAL_DATA set "storage=%IMAGE_LIBRARY_LOCAL_DATA%"
if /i "%~1"=="init-storage" (
    if defined IMAGE_LIBRARY_LOCAL_DATA (
        echo 此发行包自动使用 app 旁边的 data 目录，请在目标磁盘解压。 1>&2
        exit /b 1
    )
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\init-storage.ps1" "%~2"
    if errorlevel 1 exit /b 1
    exit /b 0
)
set "action=start --prepare --open"
if /i "%~1"=="stop" set "action="
if /i "%~1"=="status" set "action="
if /i "%~1"=="plugin" (
    if not exist "%storage%\venv\Scripts\python.exe" (
        echo 请先运行 .\start.cmd 完成基础安装，再管理插件。 1>&2
        exit /b 1
    )
    "%storage%\venv\Scripts\python.exe" "%~dp0wsl\cli.py" %*
    if errorlevel 1 exit /b 1
    exit /b 0
)
%launcher% "%~dp0wsl\cli.py" %action% %*
if not errorlevel 1 exit /b 0
:failed
if "%~1"=="" pause
exit /b 1
