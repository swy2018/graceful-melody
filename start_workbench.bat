@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ==============================================================
echo   丝竹雅韵 Graceful Melody - 交响乐谱电子化与总分谱工作台
echo ==============================================================

if exist ".venv\Scripts\python.exe" goto launch
where uv >nul 2>nul
if errorlevel 1 (
    echo [错误] 未检测到 uv，正在指引安装...
    echo 请在 PowerShell 中运行一次：powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    echo 安装完后重新双击本脚本即可自动配置环境并启动。
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [首次运行] 正在自动创建 Python 3.12 环境并安装依赖...
    uv sync --locked --no-dev
    if errorlevel 1 (
        echo [错误] 环境初始化失败，请检查网络连接后重试。
        pause
        exit /b 1
    )
)

:launch
echo 正在启动本地工作台，服务就绪后将打开浏览器。
echo 关闭此窗口即可退出工作台。
".venv\Scripts\python.exe" -m symscore.cli ui --host 127.0.0.1 --port 8765 --open-browser
if errorlevel 1 (
    echo 工作台启动失败，请检查上方错误信息及 8765 端口占用情况。
    pause
    exit /b 1
)
