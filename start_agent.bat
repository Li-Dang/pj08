@echo off
chcp 65001 >nul
title 微信AI回复Agent v1.0.0

echo.
echo ============================================================
echo   微信自动AI回复Agent v1.0.0
echo ============================================================
echo.

REM 检查 Python 是否安装
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [错误] 未检测到 Python, 请先安装 Python 3.10+
    pause
    exit /b 1
)

REM 检查虚拟环境
if not exist "venv" (
    echo [*] 创建 Python 虚拟环境...
    python -m venv venv
    if %errorlevel% neq 0 (
        echo [错误] 虚拟环境创建失败
        pause
        exit /b 1
    )
)

REM 激活虚拟环境
call venv\Scripts\activate.bat

REM 检查依赖
if not exist "venv\Lib\site-packages\fastapi" (
    echo [*] 安装依赖包...
    pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
    if %errorlevel% neq 0 (
        echo [警告] 部分依赖安装失败, 尝试继续...
    )
)

REM 检查配置文件
if not exist "config.yaml" (
    echo [错误] config.yaml 不存在!
    pause
    exit /b 1
)

REM 检查配置
echo [*] 验证配置文件...
python main.py --check-config
if %errorlevel% neq 0 (
    echo [错误] 配置文件验证失败! 请修改 config.yaml 中的 API Key
    pause
    exit /b 1
)

REM 启动 Agent
echo.
echo [*] 启动 Agent...
start "" http://127.0.0.1:8080
python main.py

pause
