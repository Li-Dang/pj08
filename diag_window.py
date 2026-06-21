# -*- coding: utf-8 -*-
"""
最小诊断脚本 — 仅验证微信窗口检测 + 侧边栏截图
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PIL import ImageGrab
import ctypes
from ctypes import wintypes


def get_real_window_rect(hwnd):
    """DWM 真实窗口边界 (排除阴影)"""
    try:
        rect = wintypes.RECT()
        result = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(9),
            ctypes.byref(rect),
            ctypes.sizeof(rect),
        )
        if result == 0:
            return (rect.left, rect.top, rect.right, rect.bottom)
    except Exception:
        pass
    try:
        import win32gui
        return win32gui.GetWindowRect(hwnd)
    except Exception:
        return None


def find_wechat():
    """查找微信窗口"""
    import win32gui

    results = []

    def _callback(hwnd, arr):
        if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
            return True
        cn = win32gui.GetClassName(hwnd)
        title = win32gui.GetWindowText(hwnd)

        # Qt5 QWindowIcon 窗口
        if 'Qt5' in cn and 'QWindowIcon' in cn:
            real_rect = get_real_window_rect(hwnd)
            if real_rect:
                w, h = real_rect[2] - real_rect[0], real_rect[3] - real_rect[1]
                if w > 200 and h > 200:
                    arr.append({"hwnd": hwnd, "title": title, "class": cn, "rect": real_rect, "w": w, "h": h})
                    return False
        return True

    win32gui.EnumWindows(_callback, results)
    return results[0] if results else None


print("1. 查找微信窗口...")
w = find_wechat()

if not w:
    print("[FAIL] 未找到 Qt5 QWindowIcon 窗口")
    print("请确认微信已启动且未被最小化")
    sys.exit(1)

left, top, right, bottom = w["rect"]
width = right - left
height = bottom - top
print(f"[OK] 找到窗口: {w['title']}  class={w['class']}")
print(f"     位置: ({left}, {top}) - ({right}, {bottom})")
print(f"     大小: {width}x{height}")

# 2. 读 config 中 sidebar 参数
from config.settings import settings
try:
    settings.load("config.yaml")
except Exception:
    pass

region = settings.perception.get("chat_list_region", [0.02, 0.12, 0.28, 0.85])
sidebar_ratio = float(settings.perception.get("sidebar_width_ratio", 0.40))
print(f"\n2. 侧边栏配置:")
print(f"     chat_list_region: {region}")
print(f"     sidebar_width_ratio: {sidebar_ratio}")

# 3. 截取侧边栏
print(f"\n3. 截取侧边栏 (先隐藏控制台 + 拉微信到前台)...")

import time

# 隐藏控制台窗口
console_hwnd = None
try:
    console_hwnd = ctypes.windll.kernel32.GetConsoleWindow()
    if console_hwnd:
        ctypes.windll.user32.ShowWindow(console_hwnd, 0)  # SW_HIDE
        time.sleep(0.2)
except Exception:
    pass

# 拉微信到前台
import win32gui
try:
    if win32gui.IsIconic(w["hwnd"]):
        win32gui.ShowWindow(w["hwnd"], 9)  # SW_RESTORE
    ctypes.windll.user32.SetForegroundWindow(w["hwnd"])
    time.sleep(0.3)
except Exception:
    pass

# 截图
x1 = int(left + width * region[0])
y1 = int(top + height * region[1])
x2 = int(left + width * region[2])
y2 = int(top + height * region[3])
print(f"     bbox: ({x1}, {y1}) - ({x2}, {y2})")
print(f"     侧边栏大小: {x2-x1}x{y2-y1}")

try:
    sidebar = ImageGrab.grab(bbox=(x1, y1, x2, y2))
    out = Path("data/diag_sidebar.png")
    out.parent.mkdir(parents=True, exist_ok=True)
    sidebar.save(out)
    print(f"[OK] 侧边栏截图已保存: {out}")
except Exception as e:
    print(f"[FAIL] 截图失败: {e}")

# 4. 截取聊天区
print("\n4. 截取聊天区...")
chat_left = int(left + width * sidebar_ratio)
chat_top = int(top + height * 0.12)
chat_right = int(right)
chat_bottom = int(bottom - height * 0.12)
print(f"     bbox: ({chat_left}, {chat_top}) - ({chat_right}, {chat_bottom})")

try:
    chat = ImageGrab.grab(bbox=(chat_left, chat_top, chat_right, chat_bottom))
    out2 = Path("data/diag_chat.png")
    chat.save(out2)
    print(f"[OK] 聊天区截图已保存: {out2}")
except Exception as e:
    print(f"[FAIL] 截图失败: {e}")

# 恢复控制台
if console_hwnd:
    try:
        ctypes.windll.user32.ShowWindow(console_hwnd, 9)  # SW_RESTORE
    except Exception:
        pass

print("\n请检查 data/diag_sidebar.png 和 data/diag_chat.png")
print("确认:")
print("  - diag_sidebar.png 只包含左侧联系人列表")
print("  - diag_chat.png 只有右侧聊天内容, 不含侧边栏")
