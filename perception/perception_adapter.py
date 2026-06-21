# -*- coding: utf-8 -*-
"""
多模态感知适配器 v2.0 — WeChat 4.0+ Pure CV 模式

适配 WeChat 4.0+ 的自绘 UI 环境:
  - UIA 全面失效 → 强制禁用
  - 纯 CV 视觉轮询 (cv_perception.CVPerception) 作为唯一感知通道
  - 通过图像差量检测触发 OCR，大幅节省 CPU

对外接口 (保持兼容):
  - get_new_messages(timeout) → 获取新消息列表
  - register_handler(handler) → 注册消息回调
  - start() / stop() → 生命周期
"""

import queue
import threading
import time
from typing import Callable, Dict, List, Optional

from config.settings import settings
from utils.logger import log

from .cv_perception import CVPerception


class PerceptionAdapter:
    """
    感知适配器 v2.0。

    WeChat 4.0+ 模式:
      - 唯一通道: Pure CV 轮询 (cv_perception)
      - UIA: 完全禁用 (启动时不初始化)

    消息流:
      CVPerception.get_new_messages() → 消重 → msg_queue → dispatch → handlers
    """

    def __init__(self):
        cfg = settings.perception
        perception_mode = cfg.get("mode", "pure_cv")

        # Pure CV 配置
        self._cv_interval = cfg.get("cv_poll_interval", 0.5)
        self._cv_threshold = cfg.get("cv_diff_threshold", 0.02)
        self._dedup_window = cfg.get("dedup_window", 5.0)
        self._ocr_enabled = cfg.get("ocr_fallback", True)

        # 微信窗口检测关键词 (支持 4.0+)
        self._window_names = cfg.get("wechat_window_names", ["微信", "WeChat"])

        # 强制禁用 UIA (WeChat 4.0+)
        self._uia_enabled = False  # 永久禁用
        if perception_mode == "hybrid":
            log.warning(
                "hybrid 模式已被废弃 (UIA 在 WeChat 4.0+ 中不可用)。"
                "已自动切换为 pure_cv 模式。"
            )

        # 消息队列 (线程安全)
        self._msg_queue: queue.Queue = queue.Queue()

        # 消重缓存: (contact, content_hash) -> timestamp
        self._dedup_cache: Dict[str, float] = {}

        # CV 感知器 (唯一通道)
        self._cv_perception: Optional[CVPerception] = None

        # 运行状态
        self._running = False
        self._handlers: List[Callable] = []

        log.info(
            f"感知适配器 v2.0: Pure CV 模式 "
            f"(间隔={self._cv_interval}s, 阈值={self._cv_threshold})"
        )

    # ========================================================================
    # 公共接口
    # ========================================================================

    def register_handler(self, handler: Callable[[Dict], None]):
        """注册消息处理器, 新消息到达时回调"""
        self._handlers.append(handler)

    def start(self):
        """启动感知 (仅 CV 通道)"""
        self._running = True

        # 唯一通道: CV 轮询
        if self._ocr_enabled:
            self._cv_perception = CVPerception(
                crop_margins=tuple(settings.perception.get("chat_crop", [0.0, 0.08, 0.0, 0.12])),
                interval=self._cv_interval,
                diff_threshold=self._cv_threshold,
                window_names=self._window_names,
            )
            self._cv_perception.start()

        # 消息分发线程 — 仅在注册了 handler 时启动, 否则会与 get_new_messages() 抢消息
        if self._handlers:
            threading.Thread(
                target=self._dispatch_loop,
                name="perception-dispatcher",
                daemon=True,
            ).start()

        # CV 轮询主循环
        threading.Thread(
            target=self._cv_poll_loop,
            name="cv-poller",
            daemon=True,
        ).start()

        log.info("感知适配器已启动 (Pure CV 模式)")

    def stop(self):
        self._running = False
        if self._cv_perception:
            self._cv_perception.stop()

    def get_new_messages(self, timeout: float = 5.0) -> List[Dict]:
        """
        同步获取新消息 (供 Agent 循环调用)。

        Returns:
            最近 timeout 秒内到达的消息列表
        """
        messages = []
        deadline = time.time() + timeout

        while time.time() < deadline:
            try:
                msg = self._msg_queue.get(timeout=0.5)
                messages.append(msg)
            except queue.Empty:
                if messages:
                    break

        return messages

    # ========================================================================
    # 内部: CV 轮询循环
    # ========================================================================

    def _cv_poll_loop(self):
        """CV 轮询主循环"""
        log.info("CV 轮询线程已启动")
        time.sleep(2)

        while self._running:
            try:
                if not self._cv_perception:
                    time.sleep(self._cv_interval)
                    continue

                msgs = self._cv_perception.get_new_messages()
                if msgs:
                    log.info(f"CV 轮询: 检测到 {len(msgs)} 条新消息")
                for msg in msgs:
                    self._on_cv_message(msg)
            except Exception as e:
                log.error(f"CV 轮询异常: {e}")

            time.sleep(self._cv_interval)

    def _on_cv_message(self, msg: Dict):
        """CV 感知消息到达入口 — 消重 + 入队"""
        # 消重检查
        dedup_key = f"{msg.get('contact_name', '')}:{msg.get('content', '')[:80]}"
        now = time.time()

        if dedup_key in self._dedup_cache:
            if now - self._dedup_cache[dedup_key] < self._dedup_window:
                return

        self._dedup_cache[dedup_key] = now

        # 清理过期缓存
        self._dedup_cache = {
            k: v for k, v in self._dedup_cache.items()
            if now - v < self._dedup_window * 2
        }

        msg["received_at"] = now
        self._msg_queue.put(msg)

    # ========================================================================
    # 内部: 消息分发
    # ========================================================================

    def _dispatch_loop(self):
        """消息分发主循环"""
        while self._running:
            try:
                msg = self._msg_queue.get(timeout=1)
                self._dispatch(msg)
            except queue.Empty:
                continue
            except Exception as e:
                log.error(f"消息分发异常: {e}")

    def _dispatch(self, msg: Dict):
        """将消息分发给所有注册的 handler"""
        for handler in self._handlers:
            try:
                handler(msg)
            except Exception as e:
                log.error(f"Handler 异常: {e}")

    # ========================================================================
    # 对外状态
    # ========================================================================

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def perception_mode(self) -> str:
        return "pure_cv"

    def get_input_box_position(self):
        """获取输入框坐标 (用于拟人化点击)"""
        if self._cv_perception:
            return self._cv_perception.get_input_box_position()
        return None
