# -*- coding: utf-8 -*-
"""
上下文记忆管理器 (Task 3.5)
为每个联系人/群聊维护一个滑动窗口的对话历史,
作为 Context 传入 LLM, 保证多轮对话的连贯性。
"""

import threading
import time
from collections import defaultdict, deque
from typing import Any, Dict, List, Optional, Tuple


class ContextManager:
    """
    滑动窗口上下文管理器。
    - 每个联系人独立维护对话历史
    - 最多保留 max_turns 轮对话
    - 支持按 token 数限制 (估算)
    """

    def __init__(
        self,
        max_turns: int = 8,
        max_tokens: int = 4096,
    ):
        self.max_turns = max_turns
        self.max_tokens = max_tokens
        self._lock = threading.Lock()

        # contact_id → deque of {role, content, timestamp}
        self._contexts: Dict[str, deque] = defaultdict(
            lambda: deque(maxlen=max_turns * 2)
        )

        # 每个联系人的最后活跃时间 (用于清理过期上下文)
        self._last_active: Dict[str, float] = {}

    def add_message(
        self,
        contact_id: str,
        role: str,
        content: str,
        metadata: Optional[Dict[str, Any]] = None,
    ):
        """添加一条消息到历史"""
        with self._lock:
            ctx = self._contexts[contact_id]
            ctx.append({
                "role": role,
                "content": content,
                "timestamp": time.time(),
                "metadata": metadata or {},
            })
            self._last_active[contact_id] = time.time()

            # 按 token 限制裁剪
            self._trim_by_tokens(contact_id)

    def get_context(
        self,
        contact_id: str,
        max_messages: Optional[int] = None,
    ) -> List[Dict[str, str]]:
        """
        获取指定联系人的对话上下文 (滑动窗口)。

        Args:
            contact_id: 联系人标识
            max_messages: 最大返回条数, None 则使用默认 max_turns

        Returns:
            [{role, content}, ...] 列表
        """
        with self._lock:
            ctx = self._contexts.get(contact_id, deque())
            limit = max_messages or (self.max_turns * 2)  # 一问一答 = 2条
            items = list(ctx)[-limit:]
            return [{"role": it["role"], "content": it["content"]} for it in items]

    def get_last_message(self, contact_id: str) -> Optional[Dict[str, Any]]:
        """获取最后一条消息"""
        with self._lock:
            ctx = self._contexts.get(contact_id, deque())
            if ctx:
                return ctx[-1]
            return None

    def clear(self, contact_id: str):
        """清空某个联系人的上下文"""
        with self._lock:
            self._contexts.pop(contact_id, None)
            self._last_active.pop(contact_id, None)

    def clear_inactive(self, max_idle_seconds: float = 3600.0):
        """
        清理超过 max_idle_seconds 秒未活跃的联系人上下文。
        防止内存占用无限增长。
        """
        now = time.time()
        with self._lock:
            expired = [
                cid for cid, last in self._last_active.items()
                if now - last > max_idle_seconds
            ]
            for cid in expired:
                self._contexts.pop(cid, None)
                self._last_active.pop(cid, None)

    def _trim_by_tokens(self, contact_id: str):
        """按 token 限制裁剪 (粗略估算: 1 中文字符 ≈ 2 tokens)"""
        if self.max_tokens <= 0:
            return

        ctx = self._contexts[contact_id]
        while ctx:
            total_chars = sum(len(it["content"]) for it in ctx)
            est_tokens = total_chars * 2
            if est_tokens <= self.max_tokens:
                break
            ctx.popleft()  # 丢弃最早的

    def get_active_contacts(self) -> List[str]:
        """获取当前有上下文的所有联系人"""
        with self._lock:
            return list(self._contexts.keys())

    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        with self._lock:
            total_messages = sum(len(ctx) for ctx in self._contexts.values())
            return {
                "active_contacts": len(self._contexts),
                "total_messages": total_messages,
            }
