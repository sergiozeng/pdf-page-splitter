@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "SCRIPT=%~dp0pdf页面分割.py"

if not exist "%SCRIPT%" (
    echo.
    echo  [错误] 找不到脚本 pdf页面分割.py
    echo         请确认本 bat 与 py 文件放在同一个文件夹内。
    echo.
    pause
    exit /b 1
)

rem ============================================================
rem  第一步：定位 Python（虚拟环境 → PATH → 常见安装目录）
rem ============================================================
set "PY="
set "PYW="

if exist "%~dp0.venv\Scripts\python.exe" (
    set "PY=%~dp0.venv\Scripts\python.exe"
    if exist "%~dp0.venv\Scripts\pythonw.exe" set "PYW=%~dp0.venv\Scripts\pythonw.exe"
)
if not defined PY if exist "%~dp0venv\Scripts\python.exe" (
    set "PY=%~dp0venv\Scripts\python.exe"
    if exist "%~dp0venv\Scripts\pythonw.exe" set "PYW=%~dp0venv\Scripts\pythonw.exe"
)

if not defined PY for %%I in (python.exe) do if not defined PY set "PY=%%~$PATH:I"
if not defined PYW for %%I in (pythonw.exe) do if not defined PYW set "PYW=%%~$PATH:I"

if not defined PY (
    for %%V in (312 311 310 39) do if not defined PY if exist "C:\Python%%V\python.exe" (
        set "PY=C:\Python%%V\python.exe"
        if exist "C:\Python%%V\pythonw.exe" set "PYW=C:\Python%%V\pythonw.exe"
    )
)

if not defined PY (
    echo.
    echo  [错误] 未检测到 Python。
    echo         请先安装 Python 3，安装时务必勾选 "Add Python to PATH"。
    echo.
    pause
    exit /b 1
)

rem ============================================================
rem  第二步：检查依赖库，缺什么装什么
rem ============================================================
"%PY%" -c "import fitz, PIL, tkinter" >nul 2>nul
if errorlevel 1 (
    echo  首次运行，正在安装依赖库 PyMuPDF / Pillow，请稍候...
    "%PY%" -m pip install --upgrade pip >nul 2>nul
    "%PY%" -m pip install PyMuPDF Pillow
    if errorlevel 1 (
        echo.
        echo  [错误] 依赖安装失败，请检查网络后重试。
        echo         也可手动执行下面这行命令，成功后再双击本文件：
        echo         "%PY%" -m pip install PyMuPDF Pillow
        echo.
        pause
        exit /b 1
    )
)

rem 拖拽支持库：缺了不影响主功能，只是不能把 PDF 直接拖进窗口
"%PY%" -c "import tkinterdnd2" >nul 2>nul
if errorlevel 1 (
    echo  正在安装拖拽支持库 tkinterdnd2 ...
    "%PY%" -m pip install tkinterdnd2 >nul 2>nul
)

rem ============================================================
rem  第三步：语法自检（有问题在这里就能看到）
rem ============================================================
"%PY%" -m py_compile "%SCRIPT%"
if errorlevel 1 (
    echo.
    echo  [错误] 脚本存在语法错误，请查看上面的提示信息。
    echo.
    pause
    exit /b 1
)

rem ============================================================
rem  第四步：启动（用 pythonw，不弹黑框）
rem ============================================================
if not defined PYW goto :run_console

echo  正在启动 PDF 页面分割工具...
start "" "%PYW%" "%SCRIPT%"

rem 等 3 秒左右，确认程序没有一闪就退出
ping -n 4 127.0.0.1 >nul 2>nul
"%SystemRoot%\System32\tasklist.exe" /FI "IMAGENAME eq pythonw.exe" /NH 2>nul | "%SystemRoot%\System32\findstr.exe" /I "pythonw.exe" >nul
if not errorlevel 1 exit /b 0

rem 没活下来 —— 去掉 pythonw，用命令行方式重跑一次，把错误显示出来
echo.
echo  [警告] 图形界面未能启动，下面用命令行方式重试，错误信息会显示出来：
echo  ------------------------------------------------------------
"%PY%" "%SCRIPT%"
echo  ------------------------------------------------------------
echo.
pause
exit /b 1

:run_console
echo  未找到 pythonw.exe，改为命令行方式启动...
"%PY%" "%SCRIPT%"
if errorlevel 1 (
    echo.
    echo  [提示] 程序异常退出，错误信息见上方。
    echo.
    pause
)
exit /b 0
