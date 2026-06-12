# -*- coding: utf-8 -*-
"""
OCR 兜底模块 — 兼容 shim。
原 ocr_fallback.py 已重写为 cv_perception.py (纯 CV 主通道)。
本文件保留向后兼容导入。
"""
from .cv_perception import CVPerception, OCRFallback

__all__ = ["CVPerception", "OCRFallback"]
