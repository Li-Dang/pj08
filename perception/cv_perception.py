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
    # 窗口定位 (WeChat 4.0+)
    # ========================================================================

    def find_wechat_window(self) -> Optional[Tuple[int, int, int, int]]:
        """
        定位微信窗口的屏幕坐标。
        WeChat 4.0+ 窗口类名已变 (不再固定为 WeChatMainWndForPC),
        因此改为按标题关键词模糊匹配。
        """
        # 方法 1: win32gui 按标题匹配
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
                    rect = win32gui.GetWindowRect(hwnd)
                    w2, h2 = rect[2] - rect[0], rect[3] - rect[1]
                    if w2 > 100 and h2 > 100 and rect[0] > -1000:
                        results.append(rect)
                        return False
                for name in self.window_names:
                    if name in title:
                        rect = win32gui.GetWindowRect(hwnd)
                        w, h = rect[2] - rect[0], rect[3] - rect[1]
                        if w <= 50 or h <= 50 or rect[0] < -1000:
                            return True
                        results.append(rect)
                        return False  # 找到第一个即停止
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
                    rect = wintypes.RECT()
                    user32.GetWindowRect(hwnd, ctypes.byref(rect))
                    return (rect.left, rect.top, rect.right, rect.bottom)
        except Exception:
            pass

        return None

    def capture_chat_area(self) -> Optional[Image.Image]:
        """
        截取微信聊天区域并裁剪。
        """
        if not HAS_PIL:
            return None

        rect = self.find_wechat_window()
        if not rect:
            return None

        # 检查微信是否在前台 (否则截到的是覆盖在上面的其他窗口)
        try:
            import win32gui
            fg = win32gui.GetForegroundWindow()
            wechat_hwnd = win32gui.FindWindow(None, None)
            # 用类名找到微信窗口 handle
            for cn in ['Qt51514QWindowIcon', 'Qt5152QWindowIcon', 'Qt514QWindowIcon']:
                hwnd = win32gui.FindWindow(cn, None)
                if hwnd:
                    wechat_hwnd = hwnd
                    break
            if fg != wechat_hwnd:
                return None  # 微信不在最前, 截到的是其他窗口
        except Exception:
            pass  # 检查失败不阻止截图

        left, top, right, bottom = rect
        width = right - left
        height = bottom - top

        if width <= 0 or height <= 0:
            return None

        # 按比例裁剪聊天区域
        cl, ct, cr, cb = self.crop_margins
        crop_left = int(left + width * cl)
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
    # 消息提取 (对外接口)
    # ========================================================================

    def get_new_messages(self) -> List[dict]:
        """
        获取当前聊天区域中的新消息。
        核心流程: 截图 → 差量检测 → OCR (仅变化时) → 消重

        Returns:
            [{"contact_name": str, "content": str, "is_group": bool, "source": "cv"}, ...]
        """
        now = time.time()

        # 1. 截图
        image = self.capture_chat_area()
        if not image:
            return []

        # 2. 差量检测 — 无变化则跳过 OCR
        if not self.has_frame_changed(image):
            return []

        # 3. OCR 冷却检查 — 避免连续触发过于频繁
        if now - self._last_ocr_time < self._ocr_cooldown:
            return []
        self._last_ocr_time = now

        # 4. 跑 OCR
        log.debug("画面变化 → 触发 OCR")
        texts = self._run_ocr(image)
        # OCR 未就绪 (如还在初始化中): 重置帧哈希, 下次触发时重新检测
        if not texts and self._last_frame_hash is not None:
            self._last_frame_hash = None
            return []

        # 5. 消重
        new_msgs = []
        for text in texts:
            text_clean = text.strip()
            if not text_clean:
                continue
            # 过滤太短的"噪声" (单个字符或纯符号)
            if len(text_clean) <= 1 and not text_clean.isalnum():
                continue
            if text_clean not in self._last_texts:
                self._last_texts.add(text_clean)
                new_msgs.append({
                    "contact_name": "CV-Detected",
                    "content": text_clean,
                    "is_group": False,
                    "source": "cv",
                })

        # 限制缓存大小
        if len(self._last_texts) > 500:
            self._last_texts = list(self._last_texts)[-200:]
            self._last_texts = set(self._last_texts)

        return new_msgs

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
