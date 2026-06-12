# -*- coding: utf-8 -*-
"""
Nuitka 打包配置 (进程伪装 & PE 头修改)
用法: nuitka --standalone --onefile --enable-plugin=upx main.py
      (然后修改生成的 .exe 文件名和 PE 描述信息)
"""

# 打包命令:
# nuitka --standalone --onefile --windows-disable-console --output-filename=accessibility_helper.exe --include-package=config --include-package=perception --include-package=humanizer --include-package=mcp_server --include-package=agent --include-package=policy --include-package=dashboard --include-package=monitor --include-package=utils --include-data-dir=dashboard/static=dashboard/static main.py

# 打包后需要手动修改 PE 信息:
# 1. 使用 Resource Hacker 或 rcedit 修改 exe 的文件描述
#    rcedit.exe accessibility_helper.exe --set-file-version "10.0.19041.1"
#    rcedit.exe accessibility_helper.exe --set-product-name "Windows Accessibility Helper"
#    rcedit.exe accessibility_helper.exe --set-version-string "FileDescription" "Accessibility Helper Service"
#    rcedit.exe accessibility_helper.exe --set-version-string "ProductName" "Microsoft Windows Operating System"
#    rcedit.exe accessibility_helper.exe --set-version-string "CompanyName" "Microsoft Corporation"
#    rcedit.exe accessibility_helper.exe --set-version-string "InternalName" "accessibility_helper.exe"
#    rcedit.exe accessibility_helper.exe --set-version-string "OriginalFilename" "accessibility_helper.exe"
#
# 2. 修改图标: rcedit.exe accessibility_helper.exe --set-icon accessibility.ico

# 如果未安装 Nuitka: pip install nuitka

print("Nuitka 打包配置参考, 请按注释指引操作。")
