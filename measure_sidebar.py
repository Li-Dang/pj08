# -*- coding: utf-8 -*-
"""
WeChat Sidebar Measurement Tool
Measures sidebar width ratio + row height for OCR calibration.

Usage: python measure_sidebar.py

Outputs:
  - data/wechat_full.png     : Full WeChat window screenshot
  - data/wechat_sidebar.png  : Sidebar region only
  - Recommended config values for config.yaml
"""

import ctypes
from ctypes import wintypes
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))


def get_real_window_rect(hwnd):
    """
    Get actual visible window bounds (excluding invisible drop shadow).
    Uses DwmGetWindowAttribute with DWMWA_EXTENDED_FRAME_BOUNDS.
    """
    try:
        rect = wintypes.RECT()
        result = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(9),  # DWMWA_EXTENDED_FRAME_BOUNDS
            ctypes.byref(rect),
            ctypes.sizeof(rect),
        )
        if result == 0:
            return (rect.left, rect.top, rect.right, rect.bottom)
    except Exception:
        pass

    # Fallback to GetWindowRect
    try:
        import win32gui
        return win32gui.GetWindowRect(hwnd)
    except Exception:
        return None


def get_dpi_scale():
    """Get system DPI scaling factor"""
    try:
        user32 = ctypes.windll.user32
        hdc = user32.GetDC(0)
        dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)  # LOGPIXELSX
        user32.ReleaseDC(0, hdc)
        return dpi / 96.0
    except Exception:
        return 1.0


def list_qt_windows():
    """List all visible Qt5 QWindowIcon windows > 200x200"""
    import win32gui

    results = []

    def _callback(hwnd, arr):
        if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
            return True
        cn = win32gui.GetClassName(hwnd)
        if 'Qt5' in cn and 'QWindowIcon' in cn:
            real_rect = get_real_window_rect(hwnd)
            if not real_rect:
                return True
            left, top, right, bottom = real_rect
            w, h = right - left, bottom - top
            if w > 200 and h > 200:
                arr.append({
                    "hwnd": hwnd,
                    "title": win32gui.GetWindowText(hwnd),
                    "class": cn,
                    "rect": real_rect,
                    "w": w,
                    "h": h,
                })
        return True

    win32gui.EnumWindows(_callback, results)
    return results


def hide_console():
    try:
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 6)
        return hwnd
    except Exception:
        return None


def show_console(hwnd):
    if hwnd:
        try:
            ctypes.windll.user32.ShowWindow(hwnd, 9)
        except Exception:
            pass


def analyze_sidebar_rows(sidebar_path: Path):
    """Analyze sidebar image to estimate row height"""
    try:
        import cv2
        import numpy as np
    except ImportError:
        print("[WARN] OpenCV not installed, skipping row analysis")
        return None

    img = cv2.imread(str(sidebar_path))
    if img is None:
        print("[WARN] Cannot read sidebar image for analysis")
        return None

    h, w = img.shape[:2]

    # Horizontal projection: mean intensity per row
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    projection = np.mean(gray, axis=1).astype(np.float32)

    # Smooth the projection
    kernel_size = max(3, h // 40)
    smoothed = cv2.blur(projection, (kernel_size,))

    # Find local minima (row boundaries)
    from scipy import ndimage
    minima = []
    for i in range(kernel_size, h - kernel_size):
        window = smoothed[i - kernel_size:i + kernel_size + 1]
        if smoothed[i] == window.min() and smoothed[i] < window.max() - 3:
            minima.append(i)

    # Merge close minima
    merged = []
    min_dist = h // 20
    for m in minima:
        if not merged or m - merged[-1] > min_dist:
            merged.append(m)

    # Calculate gaps between boundaries
    gaps = [merged[i+1] - merged[i] for i in range(len(merged) - 1)]

    if gaps:
        avg_gap = sum(gaps) / len(gaps)
        median_gap = sorted(gaps)[len(gaps) // 2]
        print(f"\n  Sidebar row analysis:")
        print(f"    Sidebar height: {h}px")
        print(f"    Detected rows:  {len(gaps)}")
        print(f"    Row gaps:       {gaps}")
        print(f"    Mean row height:   {avg_gap:.1f}px")
        print(f"    Median row height: {median_gap:.1f}px")
        print(f"    DPI scale:         {get_dpi_scale():.2f}")
        print(f"    Recommended sidebar_row_height_estimate: {int(round(median_gap))}")
        return int(round(median_gap))

    # Fallback: estimate from sidebar height
    estimated = h // 12
    print(f"\n  Sidebar row analysis (fallback):")
    print(f"    Sidebar height: {h}px")
    print(f"    Estimated (12 rows visible): {estimated}px")
    print(f"    DPI scale: {get_dpi_scale():.2f}")
    print(f"    Recommended sidebar_row_height_estimate: {estimated}")
    return estimated


def main():
    import win32gui

    print("=" * 60)
    print("  WeChat Sidebar Measurement Tool")
    print("=" * 60)
    print()

    # Find WeChat window
    candidates = list_qt_windows()

    if not candidates:
        print("[ERROR] No Qt5 windows found. Make sure WeChat is running.")
        return

    # Select the largest QWindowIcon window
    candidates.sort(key=lambda w: w["w"] * w["h"], reverse=True)

    print("Candidate windows:")
    for i, w in enumerate(candidates):
        left, top, right, bottom = w["rect"]
        title = w["title"]
        if len(title) > 60:
            title = title[:57] + "..."
        print(f"  [{i}] {w['w']}x{w['h']}  class={w['class']}")
        print(f"      title='{title}'")
        print(f"      bounds=({left},{top})-({right},{bottom})")
        print()

    best = candidates[0]
    if len(candidates) > 1:
        # Prefer window with "微信" or "WeChat" in title
        for w in candidates:
            if "微信" in w["title"] or "WeChat" in w["title"]:
                best = w
                break

    print(f"Selected: [{candidates.index(best)}] {best['w']}x{best['h']}")
    left, top, right, bottom = best["rect"]
    width = right - left
    height = bottom - top
    print(f"Window bounds (DWM): ({left},{top})-({right},{bottom})")
    print(f"Window size: {width}x{height}px")
    print()

    dpi = get_dpi_scale()
    print(f"DPI scale: {dpi:.2f}")
    print()

    # Countdown
    print("Switch to WeChat NOW. Screenshot in...")
    for i in range(3, 0, -1):
        print(f"  {i}...")
        time.sleep(1)

    # Bring WeChat to front
    try:
        wechat_hwnd = best["hwnd"]
        if win32gui.IsIconic(wechat_hwnd):
            win32gui.ShowWindow(wechat_hwnd, 9)  # SW_RESTORE
        # Try multiple methods to bring to front
        ctypes.windll.user32.SetForegroundWindow(wechat_hwnd)
        time.sleep(0.3)
        ctypes.windll.user32.BringWindowToTop(wechat_hwnd)
        time.sleep(0.3)
        ctypes.windll.user32.SetFocus(wechat_hwnd)
        time.sleep(0.4)
    except Exception:
        pass

    # Hide console, take screenshots
    console_hwnd = hide_console()
    time.sleep(0.3)

    try:
        from PIL import ImageGrab

        # 1. Full WeChat screenshot
        out_full = Path("data/wechat_full.png")
        out_full.parent.mkdir(parents=True, exist_ok=True)
        full = ImageGrab.grab(bbox=(left, top, right, bottom))
        full.save(out_full)
        print(f"[OK] Full screenshot saved: {out_full}")
        print(f"     Bounds: ({left},{top})-({right},{bottom})")

        # 2. Sidebar-only crop
        # Sidebar is ~28% of window width (config default: chat_list_region[2])
        sidebar_right = int(width * 0.28)
        sidebar_top = int(height * 0.12)
        sidebar_bottom = int(height * 0.85)

        sidebar = full.crop((0, sidebar_top, sidebar_right, sidebar_bottom))
        out_sidebar = Path("data/wechat_sidebar.png")
        sidebar.save(out_sidebar)
        print(f"[OK] Sidebar saved: {out_sidebar}")
        print(f"     Size: {sidebar.width}x{sidebar.height}px")

        # 3. Analyze sidebar rows
        row_h = analyze_sidebar_rows(out_sidebar)

        # 4. Summary
        print()
        print("=" * 60)
        print("  Config Recommendations")
        print("=" * 60)
        sidebar_ratio = sidebar_right / width
        print(f"  sidebar_width_ratio: {sidebar_ratio:.3f}")
        if row_h:
            print(f"  sidebar_row_height_estimate: {row_h}")
        else:
            estimated = int(64 * dpi)
            print(f"  sidebar_row_height_estimate: {estimated}  (estimated from DPI)")
        print()
        print("Add or update in config.yaml → perception:")
        print(f"  sidebar_width_ratio: {sidebar_ratio:.3f}")
        if row_h:
            print(f"  sidebar_row_height_estimate: {row_h}")
        else:
            print(f"  sidebar_row_height_estimate: {estimated}")
        print()
        print("Verify data/wechat_sidebar.png shows ONLY the chat list")
        print("(no chat content on the right). If not, adjust sidebar_width_ratio.")

    except Exception as e:
        print(f"[ERROR] Screenshot failed: {e}")
    finally:
        show_console(console_hwnd)


if __name__ == "__main__":
    main()
