# -*- coding: utf-8 -*-
"""
视觉感知主模块 — Pure CV Perception (WeChat 4.0+)
通过周期性截图 + 像素差量检测触发 + OCR 提取新消息。
这是 WeChat 4.0+ 自绘 UI 环境下唯一可行的感知方案。

工作流程:
  1. 每 cv_poll_interval 秒截取微信窗口指定区域 (聊天区)
  2. 与上一帧做像素哈希比对 (感知哈希 + 像素差量)
  3. 仅当检测到画面显著变化时触发 OCR 识别
  4. 消重后产生消息事件

Why this approach:
  - UIA 在 WeChat 4.0+ 中完全失效 (自绘 UI)
  - 全量 OCR 每帧都跑太耗 CPU
  - 差量检测只做一次 hash 比对, 极轻量, 变化时才跑 OCR

支持 PaddleOCR 后端 (推荐), 也可降级使用 WeChatOCR.exe。
"""

import hashlib
import os
import threading
import time
from io import BytesIO
from pathlib import Path
from typing import List, Optional, Set, Tuple

from utils.logger import log

# 侧边栏点击: 贝塞尔鼠标
try:
    from humanizer.bezier_mouse import bezier_move, click_at
    HAS_BEZIER = True
except ImportError:
    HAS_BEZIER = False

try:
    from PIL import ImageGrab, Image
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

try:
    import cv2
    import numpy as np
    HAS_CV2 = True
except ImportError:
    HAS_CV2 = False


class CVPerception:
    """
    纯计算机视觉感知器 — WeChat 4.0+ 主通道。

    核心机制: 图像差量检测 (Image Diff Detection)
    - 对连续两帧做像素级感知哈希比对
    - 变化超过阈值才视为"有新消息"
    - 然后才触发 OCR, 大幅节省 CPU
    """

    def __init__(
        self,
        crop_margins: Tuple[float, float, float, float] = (0.0, 0.08, 0.0, 0.12),
        interval: float = 0.5,
        diff_threshold: float = 0.02,
        window_names: Optional[List[str]] = None,
    ):
        """
        Args:
            crop_margins: 聊天区裁剪边距 (left%, top%, right%, bottom%)
            interval: 轮询间隔 (秒), 推荐 0.3-0.8
            diff_threshold: 变化阈值 (0.0-1.0), 越低越敏感
            window_names: 微信窗口标题关键词列表
        """
        self.crop_margins = crop_margins
        self.interval = interval
        self.diff_threshold = diff_threshold
        self.window_names = window_names or ["微信", "WeChat"]

        self._running = False
        self._ocr_engine = None
        self._last_texts: Set[str] = set()  # 消重缓存

        # 差量检测状态
        self._last_frame_hash: Optional[str] = None
        self._last_ocr_time: float = 0.0
        self._ocr_cooldown: float = 1.5  # OCR 冷却时间, 防止连续触发

        # 标题栏 OCR 缓存
        self._cached_contact_name: str = ""
        self._last_title_hash: Optional[str] = None

        # 联系人切换检测: 防止切换聊天时把历史消息当新消息
        self._last_contact_name: str = ""

        # ---- 侧边栏监控模式 ----
        self._mode: str = "sidebar"  # "sidebar" | "chat"
        self._target_contact: str = ""  # 当前对话的目标联系人 (从 sidebar 点击进入)
        self._last_chat_activity: float = 0.0  # 最后一次聊天活动时间戳
        self._sidebar_last_hash: Optional[str] = None  # 侧边栏 phash
        self._sidebar_cooldown_until: float = 0.0  # 侧边栏 OCR 冷却截止时间
        self._just_clicked_sidebar: bool = False  # 刚通过侧边栏点击进入聊天模式
        self._dpi_scale: float = 0.0  # 0 = 未检测
        self._wechat_hwnd: int = 0  # 微信窗口句柄 (find_wechat_window 自动缓存)

        # 配置读取
        from config.settings import settings
        self._chat_idle_timeout = float(
            settings.perception.get("chat_idle_timeout", 15.0)
        )
        self._sidebar_row_h_estimate = int(
            settings.perception.get("sidebar_row_height_estimate", 64)
        )

    # ========================================================================
    # 生命周期
    # ========================================================================

    def start(self):
        if not HAS_PIL:
            log.error("Pillow 未安装, 视觉感知不可用")
            return
        self._running = True
        # OCR 初始化放后台线程, 避免 PaddleOCR 模型加载阻塞启动
        threading.Thread(
            target=self._init_ocr,
            name="ocr-init",
            daemon=True,
        ).start()
        log.info(
            f"Pure CV 视觉感知已启动 "
            f"(间隔={self.interval}s, 阈值={self.diff_threshold})"
        )

    def stop(self):
        self._running = False

    # ========================================================================
    # 截图前准备: 确保微信在前台, 避免截到命令窗口
    # ========================================================================

    def _prepare_capture(self) -> bool:
        """截图前准备: 最小化控制台 + 拉微信到前台。仅在首次调用时隐藏控制台。"""
        if not hasattr(self, '_console_hidden'):
            self._console_hidden = False

        try:
            import win32gui
            import ctypes

            # 不再隐藏控制台窗口, 仅依赖启动延迟避免截图到自身

            # 拉微信到前台 (HWND 由 find_wechat_window 缓存)
            if self._wechat_hwnd:
                if win32gui.IsIconic(self._wechat_hwnd):
                    win32gui.ShowWindow(self._wechat_hwnd, 9)
                fg = win32gui.GetForegroundWindow()
                if fg != self._wechat_hwnd:
                    try:
                        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
                        fg_tid = ctypes.windll.user32.GetWindowThreadProcessId(fg, None)
                        if cur_tid != fg_tid:
                            ctypes.windll.user32.AttachThreadInput(cur_tid, fg_tid, True)
                        ctypes.windll.user32.SetForegroundWindow(self._wechat_hwnd)
                        if cur_tid != fg_tid:
                            ctypes.windll.user32.AttachThreadInput(cur_tid, fg_tid, False)
                        time.sleep(0.15)
                    except Exception:
                        pass
                return True
        except Exception:
            pass
        return False

    # ========================================================================
    # 窗口定位 (WeChat 4.0+)
    # ========================================================================

    @staticmethod
    def _get_dwm_rect(hwnd: int) -> Optional[Tuple[int, int, int, int]]:
        """使用 DWM 获取真实窗口边界 (排除不可见阴影), 与 diag_window.py 一致"""
        try:
            import ctypes
            from ctypes import wintypes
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
        return None

    def find_wechat_window(self) -> Optional[Tuple[int, int, int, int]]:
        """
        定位微信窗口的屏幕坐标 (DWM 精确边界)。
        """
        try:
            import win32gui

            def _enum_callback(hwnd, results):
                if not win32gui.IsWindowVisible(hwnd):
                    return True
                if win32gui.IsIconic(hwnd):
                    return True
                title = win32gui.GetWindowText(hwnd)
                cn = win32gui.GetClassName(hwnd)
                if 'Qt5' in cn and 'QWindowIcon' in cn:
                    rect = self._get_dwm_rect(hwnd) or win32gui.GetWindowRect(hwnd)
                    w2, h2 = rect[2] - rect[0], rect[3] - rect[1]
                    if w2 > 100 and h2 > 100 and rect[0] > -1000:
                        self._wechat_hwnd = hwnd
                        results.append(rect)
                        return False
                for name in self.window_names:
                    if name in title:
                        rect = self._get_dwm_rect(hwnd) or win32gui.GetWindowRect(hwnd)
                        w, h = rect[2] - rect[0], rect[3] - rect[1]
                        if w <= 50 or h <= 50 or rect[0] < -1000:
                            return True
                        self._wechat_hwnd = hwnd
                        results.append(rect)
                        return False
                return True

            results = []
            win32gui.EnumWindows(_enum_callback, results)
            if results:
                return results[0]
        except (ImportError, Exception):
            pass

        # 方法 2: ctypes 兜底
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            for name in self.window_names:
                hwnd = user32.FindWindowW(None, name)
                if hwnd:
                    rect = self._get_dwm_rect(hwnd)
                    if rect:
                        return rect
                    rect2 = wintypes.RECT()
                    user32.GetWindowRect(hwnd, ctypes.byref(rect2))
                    return (rect2.left, rect2.top, rect2.right, rect2.bottom)
        except Exception:
            pass

        return None

    def capture_title_bar(self) -> Optional[Image.Image]:
        """
        截取聊天面板顶部区域, 用于 OCR 识别当前聊天对象名称。
        WeChat 4.0 的联系人名显示在右侧聊天面板的顶部 (非 Windows 标题栏)。
        """
        if not HAS_PIL:
            return None

        rect = self.find_wechat_window()
        if not rect:
            return None

        left, top, right, bottom = rect
        width = right - left
        height = bottom - top

        if width <= 0 or height <= 0:
            return None

        self._prepare_capture()

        # 聊天面板从 sidebar 右侧开始 (跳过左侧会话列表)
        from config.settings import settings
        sidebar_right = float(settings.perception.get("sidebar_width_ratio", 0.35))
        panel_left = int(left + width * sidebar_right)
        name_top = int(top + height * 0.06)
        name_bottom = int(top + height * 0.14)
        name_right = int(panel_left + (right - panel_left) * 0.6)

        try:
            screenshot = ImageGrab.grab(bbox=(panel_left + 4, name_top, name_right, name_bottom))
            return screenshot
        except Exception as e:
            log.debug(f"标题栏截图失败: {e}")
            return None

    def _ocr_title_bar(self, image: Image.Image) -> str:
        """OCR 识别标题栏文字, 提取联系人名称"""
        texts = self._run_ocr(image)
        if not texts:
            log.debug("标题栏 OCR: 未识别到文字")
            return ""
        # 取置信度最高的那条
        raw = texts[0].strip()
        log.debug(f"标题栏 OCR 原始结果: '{raw}'")
        # 去除常见的 WeChat 窗口后缀
        for suffix in [" - 微信", " - WeChat", " 微信", " WeChat", " - 微信 (4", "微信 (4"]:
            if suffix in raw:
                raw = raw.split(suffix)[0].strip()
        # 过滤明显不是联系人名的标题
        noise = {"", "微信", "WeChat", "微信 (4.0", "WeChat (4.0"}
        if raw in noise:
            log.debug(f"标题栏 OCR: 结果为系统标题 '{raw}', 忽略")
            return ""
        log.info(f"标题栏 OCR → 当前联系人: '{raw}'")
        return raw

    def capture_chat_area(self) -> Optional[Image.Image]:
        """
        截取微信聊天区域并裁剪。
        """
        if not HAS_PIL:
            return None

        rect = self.find_wechat_window()
        if not rect:
            return None

        self._prepare_capture()

        left, top, right, bottom = rect
        width = right - left
        height = bottom - top

        if width <= 0 or height <= 0:
            return None

        # 按比例裁剪聊天区域 (自动排除左侧会话列表)
        cl, ct, cr, cb = self.crop_margins
        # 聊天区域至少从 sidebar 右侧开始, 避免把左侧会话列表 OCR 进去
        from config.settings import settings
        sidebar_right = float(settings.perception.get("sidebar_width_ratio", 0.35))
        effective_left = max(cl, sidebar_right)

        crop_left = int(left + width * effective_left)
        crop_top = int(top + height * ct)
        crop_right = int(right - width * cr)
        crop_bottom = int(bottom - height * cb)

        # 边界保护
        crop_left = max(0, crop_left)
        crop_top = max(0, crop_top)
        crop_right = max(crop_left + 10, crop_right)
        crop_bottom = max(crop_top + 10, crop_bottom)

        try:
            screenshot = ImageGrab.grab(bbox=(crop_left, crop_top, crop_right, crop_bottom))
            return screenshot
        except Exception as e:
            log.debug(f"截图失败: {e}")
            return None

    # ========================================================================
    # 图像差量检测 (核心)
    # ========================================================================

    def compute_frame_hash(self, image: Image.Image) -> str:
        """
        计算图像的感知哈希 (dHash / simple average hash)。

        为性能考虑, 使用简化版:
        1. 缩放到 16x16 灰度图
        2. 计算像素均值
        3. 每位 = 像素值 > 均值
        4. 返回 hex 字符串
        """
        # 缩放到 16x16 做 dHash
        small = image.resize((17, 16), Image.LANCZOS).convert("L")
        pixels = list(small.getdata())

        # 水平 dHash: 比较相邻像素
        hash_bits = []
        for row in range(16):
            for col in range(16):
                idx = row * 17 + col
                hash_bits.append("1" if pixels[idx] > pixels[idx + 1] else "0")

        # 转为 hex
        hash_int = int("".join(hash_bits), 2)
        return hex(hash_int)[2:].zfill(64)

    def hamming_distance(self, hash1: str, hash2: str) -> int:
        """计算两个 hex 哈希之间的汉明距离"""
        if len(hash1) != len(hash2):
            return 256  # 极端差异

        # 转为 int 做 XOR, 然后数 1 的个数
        try:
            int1 = int(hash1, 16)
            int2 = int(hash2, 16)
        except ValueError:
            return 256

        xor = int1 ^ int2
        return xor.bit_count()

    def has_frame_changed(self, image: Image.Image) -> bool:
        """
        判断当前帧相对上一帧是否有明显变化。

        Returns:
            True 如果变化超过阈值 (有新消息 / UI 更新)
        """
        current_hash = self.compute_frame_hash(image)

        if self._last_frame_hash is None:
            self._last_frame_hash = current_hash
            return True  # 首帧, 视为有变化

        distance = self.hamming_distance(current_hash, self._last_frame_hash)
        max_bits = 256  # 16x16 dHash = 256 bits
        change_ratio = distance / max_bits

        # 更新哈希 (无论是否触发都更新)
        self._last_frame_hash = current_hash

        changed = change_ratio > self.diff_threshold
        if changed:
            log.debug(f"画面变化检测: 汉明距离={distance}/{max_bits} ({change_ratio:.4f})")

        return changed

    # ========================================================================
    # OCR 引擎
    # ========================================================================

    def _init_ocr(self):
        """初始化 OCR 引擎 (RapidOCR 优先)"""
        try:
            from rapidocr_onnxruntime import RapidOCR
            self._ocr_engine = RapidOCR()
            log.info("OCR 引擎: RapidOCR (ONNX Runtime)")
        except Exception as e:
            log.warning(f"RapidOCR 不可用 ({e}), 降级到 WeChatOCR")
            self._ocr_engine = "wechat_ocr"

    def _ocr_paddle(self, image: Image.Image) -> List[str]:
        """使用 RapidOCR 提取文本 (已替代 PaddleOCR)"""
        if not self._ocr_engine or self._ocr_engine == "wechat_ocr":
            return []
        try:
            img_array = np.array(image)
            results, _ = self._ocr_engine(img_array)
        except Exception as e:
            log.warning(f"RapidOCR 推理失败 ({e}), 降级到 WeChatOCR")
            self._ocr_engine = "wechat_ocr"
            return []
        if not results:
            return []
        texts = []
        for bbox, text, confidence in results:
            if float(confidence) > 0.5:
                texts.append(text)
        return texts

    def _ocr_wechat(self, image: Image.Image) -> List[str]:
        """使用微信自带的 WeChatOCR.exe 提取文本"""
        wechat_ocr_paths = [
            Path("C:/Program Files (x86)/Tencent/WeChat/WeChatOCR.exe"),
            Path("C:/Program Files/Tencent/WeChat/WeChatOCR.exe"),
            Path(os.path.expandvars(r"%ProgramFiles(x86)%\Tencent\WeChat\WeChatOCR.exe")),
            Path(os.path.expandvars(r"%ProgramFiles%\Tencent\WeChat\WeChatOCR.exe")),
        ]

        ocr_exe = None
        for p in wechat_ocr_paths:
            if p.exists():
                ocr_exe = p
                break

        if not ocr_exe:
            log.debug("未找到 WeChatOCR.exe, 尝试 WeChat 安装目录子文件夹...")
            # 4.0+ 可能放在子目录
            try:
                base = Path(os.path.expandvars(r"%ProgramFiles(x86)%\Tencent\WeChat"))
                for p in base.rglob("WeChatOCR.exe"):
                    ocr_exe = p
                    break
            except Exception:
                pass

        if not ocr_exe:
            log.warning("未找到 WeChatOCR.exe — OCR 不可用")
            return []

        tmp_path = Path("data/_ocr_temp.png")
        tmp_path.parent.mkdir(parents=True, exist_ok=True)
        image.save(tmp_path)

        try:
            import subprocess
            result = subprocess.run(
                [str(ocr_exe), str(tmp_path.resolve())],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if result.returncode == 0:
                return [line.strip() for line in result.stdout.splitlines() if line.strip()]
            else:
                log.debug(f"WeChatOCR 返回非零: {result.stderr[:200]}")
                return []
        except Exception as e:
            log.debug(f"WeChatOCR 调用失败: {e}")
            return []

    def _run_ocr(self, image: Image.Image) -> List[str]:
        """统一的 OCR 入口"""
        if isinstance(self._ocr_engine, str) and self._ocr_engine == "wechat_ocr":
            return self._ocr_wechat(image)
        else:
            return self._ocr_paddle(image)

    # ========================================================================
    # 消息提取 (对外接口) — 模式分发
    # ========================================================================

    def get_new_messages(self) -> List[dict]:
        """
        获取新消息。内部按模式分发:
          - sidebar 模式: 监控侧边栏未读红点 → 发现目标联系人 → 点击打开对话
          - chat 模式: 监控聊天区域 → 差量检测 → OCR → 返回新消息
        """
        if self._mode == "sidebar":
            return self._tick_sidebar()
        else:
            return self._tick_chat()

    # ========================================================================
    # Sidebar 监控模式
    # ========================================================================

    def _tick_sidebar(self) -> List[dict]:
        """
        侧边栏监控 Tick:
        1. 截取侧边栏区域
        2. phash 变化检测
        3. 逐行扫描 → HSV 红色检测 (头像右上角)
        4. 对有红点的行 OCR → 提取联系人名称
        5. 匹配 config 联系人 → 贝塞尔点击打开对话 → 切换到 chat 模式
        """
        now = time.time()

        # 首次截图前额外延迟, 等待控制台完全退出
        if not hasattr(self, '_sidebar_first_tick_done'):
            self._sidebar_first_tick_done = True
            time.sleep(2.0)

        # 冷却检查
        if now < self._sidebar_cooldown_until:
            return []

        # 1. 截图侧边栏
        sidebar_img = self._capture_sidebar_region()
        if not sidebar_img:
            # 每 30 秒报告一次窗口未找到
            if not hasattr(self, '_last_win_warn') or now - self._last_win_warn > 30:
                log.warning("未找到微信窗口, 等待中...")
                self._last_win_warn = now
            return []

        # 转为 numpy (只转换一次, 后续复用)
        sidebar_np = cv2.cvtColor(np.array(sidebar_img), cv2.COLOR_RGB2BGR)
        sidebar_h, sidebar_w = sidebar_np.shape[:2]
        row_h = self._estimate_row_height(sidebar_h)

        # [DEBUG] 无条件保存侧边栏截图 + HSV掩码 + ROI网格 + 采样ROI
        try:
            out_dir = Path("data")
            out_dir.mkdir(parents=True, exist_ok=True)
            sidebar_img.save(str(out_dir / "sidebar_raw.png"))
            self._save_sidebar_hsv_mask(sidebar_np, out_dir)
            self._save_sidebar_roi_grid(sidebar_np, row_h, out_dir)
            self._save_sample_rois(sidebar_np, row_h, out_dir)
        except Exception as e:
            log.debug(f"侧边栏调试保存失败: {e}")

        # 首次成功捕获
        if not hasattr(self, '_sidebar_ready_logged'):
            log.info("侧边栏监控已就绪, 等待未读消息...")
            self._sidebar_ready_logged = True

        # 2. phash 变化检测
        if not self._sidebar_has_changed(sidebar_img):
            return []

        # 冷却
        if now - self._last_ocr_time < self._ocr_cooldown:
            return []
        self._last_ocr_time = now

        # 3. 逐行扫描红点
        log.debug(f"侧边栏扫描: h={sidebar_h}px, 估算行高={row_h}px")
        unread_ys = self._scan_sidebar_for_unread(sidebar_np, row_h)

        # 无条件保存检测结果图 (有红点画框, 无红点留空, 便于确认管线执行)
        self._save_sidebar_debug(sidebar_img, sidebar_np, unread_ys, row_h)

        if not unread_ys:
            log.debug("侧边栏扫描: 无红点")
            return []

        log.info(f"侧边栏检测到 {len(unread_ys)} 个未读行")

        # 5. 从上到下处理, 找第一个匹配的配置联系人
        for row_y in unread_ys:
            contact_name = self._ocr_sidebar_contact(sidebar_img, row_y, row_h, sidebar_w)
            if not contact_name:
                continue

            log.info(f"侧边栏 OCR → '{contact_name}' (y={row_y})")

            if self._is_configured_contact(contact_name):
                log.info(f"[命中] 侧边栏联系人 '{contact_name}' 匹配配置, 打开对话")
                self._click_sidebar_row(row_y, row_h)
                self._target_contact = contact_name
                self._mode = "chat"
                self._last_chat_activity = time.time()

                # 重置聊天区状态, 让下次 _tick_chat 以当前内容为基线
                self._last_frame_hash = None
                self._last_contact_name = ""
                self._last_texts.clear()
                self._just_clicked_sidebar = True  # 标记为侧边栏点击触发
                self._sidebar_cooldown_until = time.time() + 1.5

                # 等待对话框加载
                time.sleep(0.3)
                return []

        return []

    def _capture_sidebar_region(self) -> Optional[Image.Image]:
        """截取侧边栏区域 (联系人列表)"""
        if not HAS_PIL:
            return None

        rect = self.find_wechat_window()
        if not rect:
            return None

        left, top, right, bottom = rect
        width = right - left
        height = bottom - top

        if width <= 0 or height <= 0:
            return None

        from config.settings import settings
        region = settings.perception.get("chat_list_region", [0.02, 0.12, 0.28, 0.85])
        x1 = int(left + width * region[0])
        y1 = int(top + height * region[1])
        x2 = int(left + width * region[2])
        y2 = int(top + height * region[3])

        x1 = max(0, x1)
        y1 = max(0, y1)
        x2 = max(x1 + 10, x2)
        y2 = max(y1 + 10, y2)

        try:
            self._prepare_capture()
            log.info(f"侧边栏截图 bbox=({x1},{y1})-({x2},{y2}) region={region} win=({left},{top},{right},{bottom})")
            return ImageGrab.grab(bbox=(x1, y1, x2, y2))
        except Exception as e:
            log.debug(f"侧边栏截图失败: {e}")
            return None

    def _sidebar_has_changed(self, image: Image.Image) -> bool:
        """侧边栏区域 phash 变化检测"""
        current_hash = self.compute_frame_hash(image)

        if self._sidebar_last_hash is None:
            self._sidebar_last_hash = current_hash
            return True

        distance = self.hamming_distance(current_hash, self._sidebar_last_hash)
        self._sidebar_last_hash = current_hash

        changed = distance / 256.0 > self.diff_threshold
        if changed:
            log.debug(f"侧边栏变化: 汉明距离={distance}")
        return changed

    def _get_dpi_scale(self) -> float:
        """获取系统 DPI 缩放因子 (缓存)"""
        if self._dpi_scale > 0:
            return self._dpi_scale
        try:
            import ctypes
            user32 = ctypes.windll.user32
            hdc = user32.GetDC(0)
            dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)
            user32.ReleaseDC(0, hdc)
            self._dpi_scale = dpi / 96.0
        except Exception:
            self._dpi_scale = 1.0
        return self._dpi_scale

    def _estimate_row_height(self, sidebar_h: int) -> int:
        """估算侧边栏每行高度 (考虑 DPI)"""
        base = self._sidebar_row_h_estimate
        scale = self._get_dpi_scale()
        estimated = int(base * scale)
        # 合理性检查: 可见行数应在 8-20 之间
        visible_rows = sidebar_h / estimated
        if visible_rows < 6:
            estimated = sidebar_h // 6
        elif visible_rows > 22:
            estimated = sidebar_h // 22
        return max(44, min(100, estimated))

    def _scan_sidebar_for_unread(
        self, sidebar_np: np.ndarray, row_h: int
    ) -> List[int]:
        """
        滑动窗口扫描侧边栏, 检测每行头像右上角是否有红色未读角标。
        跳过顶部搜索栏区域 (~8% 高度)。
        返回有红点的行 Y 坐标列表 (去重后, 从上到下)。
        """
        h, w = sidebar_np.shape[:2]
        stride = max(row_h // 3, 1)
        avatar_w = row_h  # 头像宽度 ≈ 行高 (正方形)

        # 跳过顶部搜索/标签栏
        skip_top = int(h * 0.035)

        detections: List[int] = []

        for y in range(skip_top, max(skip_top + 1, h - row_h), stride):
            # 红点 ROI: 头像右上角, 放宽边界以完整包裹 "99+" 大红点
            badge_x1 = int(avatar_w * 0.55)
            badge_x2 = int(avatar_w * 0.90)
            badge_y1 = int(row_h * -0.05)   # 负值会被边界保护 clamp 到 0
            badge_y2 = int(row_h * 0.45)    # 从 0.30 扩到 0.45, 解决大红点底部截断

            # 边界保护
            badge_x1 = max(0, min(badge_x1, w - 2))
            badge_x2 = max(badge_x1 + 2, min(badge_x2, w))
            badge_y1 = max(0, min(badge_y1, h - 2))
            badge_y2 = max(badge_y1 + 2, min(badge_y2, h))

            roi = sidebar_np[y + badge_y1:y + badge_y2, badge_x1:badge_x2]
            if roi.size > 0 and self._has_red_badge(roi):
                detections.append(y)

        # 去重: 合并相邻检测 (距离 < row_h/2)
        if not detections:
            return []
        detections.sort()
        merged = [detections[0]]
        for y in detections[1:]:
            if y - merged[-1] > row_h // 2:
                merged.append(y)
        return merged

    def _has_red_badge(self, roi: np.ndarray) -> bool:
        """
        红色未读角标检测 — 两段 HSV + 轮廓形状验证。

        红色文字（如"有人@我"）与红点的区别:
          - 红点: 小实心圆 (5-100px), 圆形度高, 像素密集
          - 红色文字: 笔画分散, 圆形度低, 实心度低

        通过轮廓面积、圆形度、实心度、密度四重过滤, 彻底排除文字误检。
        """
        if roi.size == 0 or roi.shape[0] < 10 or roi.shape[1] < 10:
            return False

        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)

        # 红色段 1: 0° ~ 10°, 饱和度 > 100 排除浅粉/暖灰
        lower1 = np.array([0, 100, 100], dtype=np.uint8)
        upper1 = np.array([10, 255, 255], dtype=np.uint8)
        mask1 = cv2.inRange(hsv, lower1, upper1)

        # 红色段 2: 160° ~ 180°
        lower2 = np.array([160, 100, 100], dtype=np.uint8)
        upper2 = np.array([180, 255, 255], dtype=np.uint8)
        mask2 = cv2.inRange(hsv, lower2, upper2)

        red_mask = cv2.bitwise_or(mask1, mask2)
        red_pixels = cv2.countNonZero(red_mask)

        # 快速排除: 红色像素总量不足
        if red_pixels < 10:
            return False

        # 轮廓分析: 红点是紧凑团块, 文字是分散笔画
        contours, _ = cv2.findContours(
            red_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )
        if not contours:
            return False

        largest = max(contours, key=cv2.contourArea)
        area = cv2.contourArea(largest)

        # 面积过滤: 红点 8-20000 px²
        if area < 8 or area > 20000:
            return False

        # 圆形度: 4π*area/perimeter², 1.0=正圆, 文字笔画 <0.4
        perimeter = cv2.arcLength(largest, True)
        if perimeter <= 0:
            return False
        circularity = 4 * np.pi * area / (perimeter * perimeter)
        if circularity < 0.5:
            return False

        # 实心度: area/convex_hull_area, 红点 0.25-0.80
        hull = cv2.convexHull(largest)
        hull_area = cv2.contourArea(hull)
        if hull_area <= 0:
            return False
        solidity = area / hull_area
        if solidity < 0.20 or solidity > 0.97:
            return False

        # 密度: 仅统计轮廓包围盒内的红色像素, 排除 ROI 其他区域噪点干扰
        bx, by, bw, bh = cv2.boundingRect(largest)
        bbox_area = bw * bh
        if bbox_area <= 0:
            return False
        bbox_mask = red_mask[by:by + bh, bx:bx + bw]
        bbox_red_pixels = cv2.countNonZero(bbox_mask)
        density = bbox_red_pixels / bbox_area
        if density < 0.20 or density > 0.99:
            return False

        return True

    @staticmethod
    def _save_sidebar_hsv_mask(sidebar_np: np.ndarray, out_dir: Path):
        """保存全侧边栏 HSV 红色掩码 (白色=检测到的红色像素)"""
        hsv_full = cv2.cvtColor(sidebar_np, cv2.COLOR_BGR2HSV)
        lower1 = np.array([0, 100, 100], dtype=np.uint8)
        upper1 = np.array([10, 255, 255], dtype=np.uint8)
        lower2 = np.array([160, 100, 100], dtype=np.uint8)
        upper2 = np.array([180, 255, 255], dtype=np.uint8)
        mask_full = cv2.bitwise_or(
            cv2.inRange(hsv_full, lower1, upper1),
            cv2.inRange(hsv_full, lower2, upper2),
        )
        cv2.imwrite(str(out_dir / "sidebar_hsv_mask.png"), mask_full)

    def _save_sidebar_roi_grid(
        self, sidebar_np: np.ndarray, row_h: int, out_dir: Path
    ):
        """保存 ROI 网格叠加图 (黄色框=所有扫描窗口位置)"""
        h, w = sidebar_np.shape[:2]
        avatar_w = row_h
        grid = sidebar_np.copy()
        overlay = grid.copy()
        stride = max(row_h // 3, 1)
        skip_top = int(h * 0.035)
        for y in range(skip_top, max(skip_top + 1, h - row_h), stride):
            bx1 = max(0, min(int(avatar_w * 0.55), w - 2))
            bx2 = max(bx1 + 2, min(int(avatar_w * 0.90), w))
            by1 = max(0, min(int(row_h * -0.05), h - 2))
            by2 = max(by1 + 2, min(int(row_h * 0.45), h))
            cv2.rectangle(overlay, (bx1, y + by1), (bx2, y + by2), (0, 255, 255), 1)
        cv2.addWeighted(overlay, 0.35, grid, 0.65, 0, grid)
        cv2.imwrite(str(out_dir / "sidebar_roi_grid.png"), grid)

    def _save_sample_rois(
        self, sidebar_np: np.ndarray, row_h: int, out_dir: Path
    ):
        """采样保存前3行的ROI截图, 便于调试传入 _has_red_badge 的实际图像"""
        h, w = sidebar_np.shape[:2]
        avatar_w = row_h
        skip_top = int(h * 0.035)
        stride = max(row_h // 3, 1)
        sample_ys = []
        for y in range(skip_top, max(skip_top + 1, h - row_h), stride):
            sample_ys.append(y)
            if len(sample_ys) >= 3:
                break

        for i, y in enumerate(sample_ys):
            bx1 = max(0, min(int(avatar_w * 0.55), w - 2))
            bx2 = max(bx1 + 2, min(int(avatar_w * 0.90), w))
            by1 = max(0, min(int(row_h * -0.05), h - 2))
            by2 = max(by1 + 2, min(int(row_h * 0.45), h - y))
            roi = sidebar_np[y + by1:y + by2, bx1:bx2]
            if roi.size > 0:
                cv2.imwrite(str(out_dir / f"sidebar_sample_roi_{i}_y{y}.png"), roi)

    def _save_sidebar_debug(
        self, sidebar_pil: Image.Image, sidebar_np: np.ndarray,
        unread_ys: List[int], row_h: int,
    ):
        """保存检测结果调试截图: 行框 + 每行ROI放大 (原图/掩码/轮廓)"""
        try:
            out_dir = Path("data")
            out_dir.mkdir(parents=True, exist_ok=True)
            h, w = sidebar_np.shape[:2]
            avatar_w = row_h

            # ---- 检测结果: 行框(红) + ROI(绿) ----
            debug = sidebar_np.copy()
            for y in unread_ys:
                cv2.rectangle(debug, (0, y), (w - 1, y + row_h), (0, 0, 255), 2)
                bx1 = int(avatar_w * 0.55)
                bx2 = int(avatar_w * 0.90)
                cv2.rectangle(debug, (bx1, y), (bx2, y + int(row_h * 0.45)), (0, 255, 0), 1)
            cv2.imwrite(str(out_dir / "sidebar_debug.png"), debug)

            # ---- 每个检出行: ROI 原图 + 红色掩码 + 轮廓 ----
            lower1 = np.array([0, 100, 100], dtype=np.uint8)
            upper1 = np.array([10, 255, 255], dtype=np.uint8)
            lower2 = np.array([160, 100, 100], dtype=np.uint8)
            upper2 = np.array([180, 255, 255], dtype=np.uint8)

            for i, y in enumerate(unread_ys):
                bx1 = max(0, min(int(avatar_w * 0.55), w - 2))
                bx2 = max(bx1 + 2, min(int(avatar_w * 0.90), w))
                by2 = max(1, min(int(row_h * 0.45), h - y))
                roi = sidebar_np[y:y + by2, bx1:bx2]
                if roi.size == 0:
                    continue

                # ROI 原图
                cv2.imwrite(str(out_dir / f"sidebar_roi_y{y}_a_original.png"), roi)

                # ROI 红色掩码
                roi_hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
                roi_mask = cv2.bitwise_or(
                    cv2.inRange(roi_hsv, lower1, upper1),
                    cv2.inRange(roi_hsv, lower2, upper2),
                )
                cv2.imwrite(str(out_dir / f"sidebar_roi_y{y}_b_mask.png"), roi_mask)

                # ROI 轮廓
                contours, _ = cv2.findContours(
                    roi_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
                )
                contour_viz = roi.copy()
                cv2.drawContours(contour_viz, contours, -1, (0, 255, 0), 1)
                for cnt in contours:
                    if cv2.contourArea(cnt) > 10:
                        cx, cy, cw, ch = cv2.boundingRect(cnt)
                        cv2.rectangle(contour_viz, (cx, cy), (cx + cw, cy + ch), (255, 0, 0), 1)
                cv2.imwrite(str(out_dir / f"sidebar_roi_y{y}_c_contours.png"), contour_viz)

        except Exception as e:
            log.debug(f"检测详情调试保存失败: {e}")

    def _ocr_sidebar_contact(
        self, sidebar_pil: Image.Image, row_y: int, row_h: int, sidebar_w: int
    ) -> str:
        """
        OCR 侧边栏某一行的联系人名称。
        仅截取行的上半部分 (昵称区域), 排除时间戳和右侧杂讯。
        """
        # 昵称区域: 头像右侧 ~ 到 68% 行宽
        avatar_right = row_h
        name_h = int(row_h * 0.45)
        shift = int(name_h * 0.25)  # 下移量 (从 0.5 上移 1/4 = 0.25)
        name_left = min(avatar_right + 2, sidebar_w - 10)
        name_right = min(int(sidebar_w * 0.68), sidebar_w - 2)
        # 左移 1/4 宽度
        crop_w = name_right - name_left
        left_shift = int(crop_w * 0.25)
        name_left = max(0, name_left - left_shift)
        name_right = max(name_left + 2, name_right - left_shift)
        name_top = max(0, row_y + shift)
        name_bottom = max(name_top + 4, row_y + shift + name_h)

        if name_right <= name_left or name_bottom <= name_top:
            log.debug(f"侧边栏OCR: 无效裁剪区域 l={name_left} r={name_right} t={name_top} b={name_bottom}")
            return ""

        try:
            name_crop = sidebar_pil.crop((name_left, name_top, name_right, name_bottom))
        except Exception:
            return ""

        # 保存裁剪区供调试
        try:
            from pathlib import Path
            out = Path(f"data/sidebar_ocr_crop_y{row_y}.png")
            out.parent.mkdir(parents=True, exist_ok=True)
            name_crop.save(out)
        except Exception:
            pass

        texts = self._run_ocr(name_crop)
        log.info(f"侧边栏OCR 原始结果 (y={row_y}): {texts}")
        return self._extract_contact_name(texts)

    @staticmethod
    def _extract_contact_name(texts: List[str]) -> str:
        """从侧边栏行 OCR 结果中提取联系人名称 (过滤时间戳等噪声)"""
        import re
        for text in texts:
            text = text.strip()
            if not text:
                continue
            # 过滤纯时间戳: "00:57", "上午 10:30"
            if re.match(r'^\d{1,2}[:：]\d{2}$', text):
                continue
            if re.match(r'^(上午|下午|凌晨|早上|晚上|中午)\s*\d', text):
                continue
            # 过滤纯数字
            if text.isdigit() and len(text) <= 2:
                continue
            # 过滤有效数字 (如 "+1", "99+")
            if re.match(r'^\[\d+[条\+]\]$', text):
                continue
            if len(text) >= 1:
                return text
        return ""

    def _click_sidebar_row(self, row_y: int, row_h: int) -> None:
        """
        移动鼠标并点击侧边栏某一行, 以打开该联系人的对话框。
        使用 win32api 底层鼠标事件, 确保可靠投递到前台窗口。
        """
        rect = self.find_wechat_window()
        if not rect:
            log.warning("点击侧边栏失败: 未找到微信窗口")
            return

        win_left, win_top, win_right, win_bottom = rect
        win_width = win_right - win_left
        win_height = win_bottom - win_top

        from config.settings import settings
        region = settings.perception.get("chat_list_region", [0.02, 0.12, 0.28, 0.85])

        # 确保微信在前台, 否则点击会落到其他窗口
        self._prepare_capture()
        time.sleep(0.2)

        # 验证前台窗口
        try:
            import win32gui
            fg_hwnd = win32gui.GetForegroundWindow()
            fg_title = win32gui.GetWindowText(fg_hwnd)
            log.info(f"前台窗口: '{fg_title}' (hwnd={fg_hwnd}, 微信hwnd={self._wechat_hwnd})")
            if fg_hwnd != self._wechat_hwnd:
                log.warning(f"微信可能不在前台! 点击可能无效")
        except Exception:
            pass

        # 计算点击坐标
        sidebar_left = win_left + int(win_width * region[0])
        sidebar_top = win_top + int(win_height * region[1])

        # X: 侧边栏区域左起约 25% 处, 落在联系人名称区域 (避免点到消息预览)
        sidebar_region_w = int(win_width * (region[2] - region[0]))
        click_x = sidebar_left + max(8, sidebar_region_w // 4) - 20

        # Y: 对齐 OCR 识别到的联系人名称垂直中心 (而非行中心, 避免点到下一行)
        name_h = int(row_h * 0.45)
        name_shift = int(name_h * 0.25)
        name_center_y = row_y + name_shift + name_h // 2 - 30
        click_y = sidebar_top + name_center_y

        log.info(
            f"点击侧边栏: ({click_x}, {click_y}) "
            f"row_y={row_y} name_center_off={name_center_y - row_y} row_h={row_h}"
        )

        # win32api 底层点击 (比 pynput 更可靠, 不依赖第三方库)
        try:
            import win32api
            import win32con
            # 贝塞尔移动鼠标到目标位置
            if HAS_BEZIER:
                try:
                    bezier_move(click_x, click_y, duration=0.3)
                except Exception:
                    win32api.SetCursorPos((click_x, click_y))
                    time.sleep(0.03)
            else:
                win32api.SetCursorPos((click_x, click_y))
                time.sleep(0.03)

            time.sleep(0.05)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
            time.sleep(0.06)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
            time.sleep(0.05)
            log.info("侧边栏点击完成")
        except Exception as e:
            log.error(f"侧边栏点击失败: {e}")

    def _is_configured_contact(self, name: str) -> bool:
        """检查联系人名称是否匹配 config 中配置的规则"""
        if not name:
            return False
        from config.settings import settings
        for contact in settings.contacts:
            rules = contact.get("match", [])
            if isinstance(rules, str):
                rules = [rules]
            for rule in rules:
                if not rule:
                    continue
                if rule == name:
                    return True
                if rule in name or name in rule:
                    return True
                # 模糊匹配: 同长度, 差 1 字符 (OCR 容错)
                if len(rule) == len(name):
                    diffs = sum(1 for a, b in zip(rule, name) if a != b)
                    if diffs == 1:
                        return True
        return False

    # ========================================================================
    # Chat 对话模式
    # ========================================================================

    def _tick_chat(self) -> List[dict]:
        """
        聊天区域监控 Tick: 截图 → 差量检测 → OCR → 消重 → 返回新消息。
        同时检测空闲超时, 超时后切回 sidebar 模式。
        """
        now = time.time()

        # 空闲超时: 切回侧边栏模式
        idle = now - self._last_chat_activity
        if idle > self._chat_idle_timeout:
            log.info(f"对话空闲 {idle:.0f}s, 切回侧边栏监控")
            self._mode = "sidebar"
            self._target_contact = ""
            self._last_frame_hash = None
            self._last_contact_name = ""
            return []

        # 1. 截图
        image = self.capture_chat_area()
        if not image:
            return []

        # 2. 差量检测 — 无变化则跳过 OCR
        if not self.has_frame_changed(image):
            return []

        # 画面有变化即重置空闲计时 (覆盖"正在输入"等无文字场景)
        self._last_chat_activity = now

        # 3. OCR 冷却检查 — 避免连续触发过于频繁
        if now - self._last_ocr_time < self._ocr_cooldown:
            return []
        self._last_ocr_time = now

        # 4. 跑 OCR
        log.debug("画面变化 → 触发 OCR")
        texts = self._run_ocr(image)
        if not texts and self._last_frame_hash is not None:
            self._last_frame_hash = None
            return []

        # 5. 识别当前聊天对象
        # 侧边栏已识别联系人 → 直接使用, 不再依赖标题栏 OCR
        if self._target_contact:
            contact_name = self._target_contact
        else:
            contact_name = self._get_contact_name()

        # 5.5 联系人切换检测: 把当前可见消息作为基线, 不当作新消息
        if contact_name and contact_name != self._last_contact_name:
            log.info(f"聊天对象切换: {self._last_contact_name or '(无)'} → {contact_name}")
            self._last_contact_name = contact_name
            self._last_texts = {t.strip() for t in texts if t.strip()}
            self._last_frame_hash = None
            self._last_chat_activity = now

            # 侧边栏点击触发的切换: 提取最新消息作为新消息, 避免被基线吸收
            if self._just_clicked_sidebar:
                self._just_clicked_sidebar = False
                unread_msgs = self._extract_unread_messages(texts, contact_name)
                if unread_msgs:
                    for m in unread_msgs:
                        self._last_texts.add(m["content"])
                    log.info(f"[侧边栏切换] 提取到 {len(unread_msgs)} 条未读消息")
                    return unread_msgs

            return []

        # 6. 消重 + 噪声过滤
        new_msgs = []
        for text in texts:
            text_clean = text.strip()
            if not text_clean:
                continue
            if len(text_clean) <= 1 and not text_clean.isalnum():
                continue
            if self._is_timestamp_noise(text_clean):
                continue
            if text_clean in {"搜索", "Search", "搜一搜", "取消", "发送"}:
                continue
            if self._is_sidebar_noise(text_clean):
                continue
            if text_clean not in self._last_texts:
                self._last_texts.add(text_clean)
                is_group = self._is_group_chat(contact_name)
                new_msgs.append({
                    "contact_name": contact_name or "未知联系人",
                    "content": text_clean,
                    "is_group": is_group,
                    "source": "cv",
                })

        if new_msgs:
            self._last_chat_activity = now

        # 限制缓存大小
        if len(self._last_texts) > 500:
            self._last_texts = list(self._last_texts)[-200:]
            self._last_texts = set(self._last_texts)

        return new_msgs

    # ========================================================================
    # 辅助: 联系人名称识别
    # ========================================================================

    def _get_contact_name(self) -> str:
        """
        通过 OCR 标题栏获取当前聊天对象名称。
        仅在标题栏画面变化时重新 OCR, 其余时间使用缓存。
        """
        title_img = self.capture_title_bar()
        if not title_img:
            return self._cached_contact_name

        title_hash = self.compute_frame_hash(title_img)
        if title_hash == self._last_title_hash and self._cached_contact_name:
            return self._cached_contact_name

        self._last_title_hash = title_hash
        name = self._ocr_title_bar(title_img)
        if name:
            self._cached_contact_name = name
        return self._cached_contact_name

    @staticmethod
    def _is_group_chat(contact_name: str) -> bool:
        """判断当前聊天是否为群聊"""
        if not contact_name:
            return False
        # 群聊特征: 包含"群"字, 或名称较长且包含顿号(群成员分隔符)
        if "群" in contact_name:
            return True
        if len(contact_name) > 8 and ("、" in contact_name or "," in contact_name):
            return True
        return False

    @staticmethod
    def _is_timestamp_noise(text: str) -> bool:
        """过滤 OCR 误识别的时间戳 (如 '16:06', '15:49', '上午 10:30')"""
        import re
        # 纯时间格式: HH:MM 或 HH:MM:SS
        if re.match(r'^\d{1,2}[:：]\d{2}([:：]\d{2})?$', text):
            return True
        # 带上午/下午/凌晨前缀
        if re.match(r'^(上午|下午|凌晨|早上|晚上|中午)\s*\d{1,2}[：:]\d{2}', text):
            return True
        # 昨天/今天 + 时间
        if re.match(r'^(昨天|今天|前天|明天)\s*\d{1,2}[：:]\d{2}', text):
            return True
        return False

    @staticmethod
    def _is_sidebar_noise(text: str) -> bool:
        """过滤来自侧边栏会话列表的 OCR 噪声"""
        import re
        # 小程序卡片: "[小程序]" 或 "：[小程序]"
        if "[小程序]" in text or "[小程序" in text:
            return True
        # 未读计数前缀: "[2条]", "[99+]"
        if re.match(r'^\[\d+[条\+]\]', text):
            return True
        # 侧边栏预览格式: "联系人名：消息预览" 或 "联系人名:消息预览"
        # 特征: 2-4个字后面紧跟中文冒号或英文冒号
        if re.match(r'^.{2,6}[：:].{1,30}$', text):
            return True
        # 纯联系人名或群名 (2-8个字, 没有标点/空格, 很可能只是侧边栏条目)
        if re.match(r'^[一-鿿\w]{2,8}$', text) and not any(
            kw in text for kw in ("你", "我", "他", "她", "吗", "呢", "吧", "啊", "哦")
        ):
            return True
        return False

    def _extract_unread_messages(
        self, texts: List[str], contact_name: str
    ) -> List[dict]:
        """
        从 OCR 文本中提取未读消息 (侧边栏点击进入聊天后的首批消息)。
        WeChat 打开对话时自动滚动到底部, OCR 结果从上到下排列,
        最后一条非噪声文本即为触发红点的未读消息。
        """
        clean_texts = []
        for text in texts:
            text_clean = text.strip()
            if not text_clean or len(text_clean) <= 1:
                continue
            if self._is_timestamp_noise(text_clean):
                continue
            if self._is_sidebar_noise(text_clean):
                continue
            if text_clean in {"搜索", "Search", "搜一搜", "取消", "发送"}:
                continue
            clean_texts.append(text_clean)

        if not clean_texts:
            log.debug("侧边栏切换: OCR 未提取到有效文本")
            return []

        # 取最后一条 (最新消息在聊天底部)
        last_msg = clean_texts[-1]
        is_group = self._is_group_chat(contact_name)
        log.info(f"侧边栏切换 → 未读消息: '{last_msg[:60]}'")
        return [{
            "contact_name": contact_name,
            "content": last_msg,
            "is_group": is_group,
            "source": "cv",
        }]

    # ========================================================================
    # 辅助: 输入框 / 发送按钮坐标推算
    # ========================================================================

    def get_input_box_position(self) -> Optional[Tuple[int, int]]:
        """
        推算输入框中心点坐标 (像素级)。
        基于窗口位置 + config 中的 input_box_region 百分比。
        """
        rect = self.find_wechat_window()
        if not rect:
            return None

        from config.settings import settings
        region = settings.perception.get("input_box_region", [0.45, 0.88, 0.95, 0.95])
        left, top, right, bottom = rect
        width = right - left
        height = bottom - top

        x = int(left + width * (region[0] + region[2]) / 2)
        y = int(top + height * (region[1] + region[3]) / 2)
        return (x, y)

    @property
    def is_running(self) -> bool:
        return self._running


# 向后兼容别名
OCRFallback = CVPerception
