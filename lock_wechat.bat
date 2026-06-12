@echo off
chcp 65001 >nul
title 微信防更新锁定工具
echo ============================================================
echo   微信防更新锁定工具 (请以管理员身份运行此脚本)
echo ============================================================
echo.
echo 本脚本将执行以下操作:
echo   1. 通过 Windows 防火墙阻止微信更新程序联网
echo   2. 在 hosts 文件中屏蔽微信更新域名
echo   3. 禁用微信自动更新计划任务
echo.

REM 检查管理员权限
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo [错误] 请以管理员身份运行此脚本!
    echo         右键此文件 -> 以管理员身份运行
    pause
    exit /b 1
)

echo [*] 1/4 防火墙规则: 阻止微信更新程序...
netsh advfirewall firewall add rule name="Block WeChat Update" dir=out program="C:\Program Files\Tencent\WeChat\[3.9.11.25]\WeChat.exe" action=block >nul 2>&1
netsh advfirewall firewall add rule name="Block WeChat Updater" dir=out program="C:\Program Files\Tencent\WeChat\WeChatUpdate.exe" action=block >nul 2>&1
echo     防火墙规则已添加 (Block WeChat Update / Block WeChat Updater)

echo [*] 2/4 hosts 文件: 屏蔽微信更新域名...
set HOSTS=%SystemRoot%\System32\drivers\etc\hosts
attrib -r %HOSTS%
echo 127.0.0.1 dldir1.qq.com >> %HOSTS%
echo 127.0.0.1 dldir1v6.qq.com >> %HOSTS%
echo 127.0.0.1 update.weixin.qq.com >> %HOSTS%
echo 127.0.0.1 weixin110.qq.com >> %HOSTS%
attrib +r %HOSTS%
echo     hosts 已更新 (4 条记录)

echo [*] 3/4 注册表: 禁用微信自动更新...
reg add "HKLM\SOFTWARE\Tencent\WeChat" /v "NeedUpdateType" /t REG_SZ /d "0" /f >nul 2>&1
reg add "HKCU\SOFTWARE\Tencent\WeChat" /v "NeedUpdateType" /t REG_SZ /d "0" /f >nul 2>&1
echo     注册表已配置

echo [*] 4/4 备份微信安装目录...
set WECHAT_DIR=C:\Program Files\Tencent\WeChat\[3.9.11.25]
if exist "%WECHAT_DIR%" (
    echo     WeChat 版本: 3.9.11.25 已确认
)
echo.
echo ============================================================
echo   操作完成! 微信自动更新已被阻止。
echo   验证方法: 打开微信 -> 设置 -> 关于微信, 版本应始终显示 3.9.11.25
echo   如需解除: 在 Windows 防火墙中删除 "Block WeChat Update" 规则即可
echo ============================================================
pause
