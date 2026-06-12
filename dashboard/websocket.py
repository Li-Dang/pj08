# -*- coding: utf-8 -*-
"""
WebSocket 管理器 (Task 4.3)
向 Dashboard 前端实时推送待确认消息通知。
"""

import asyncio
import json
import threading
from typing import Any, Dict, List, Set

from utils.logger import log

try:
    from fastapi import WebSocket
    HAS_FASTAPI = True
except ImportError:
    HAS_FASTAPI = False


class WebSocketManager:
    """WebSocket 连接管理器, 支持广播和单播"""

    def __init__(self):
        self._connections: Set[WebSocket] = set()
        self._lock = threading.Lock()
        self._pending_queue: asyncio.Queue = None

    def _ensure_queue(self):
        if self._pending_queue is None:
            try:
                loop = asyncio.get_event_loop()
            except RuntimeError:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
            self._pending_queue = asyncio.Queue()

    async def connect(self, websocket: WebSocket):
        """接受新的 WebSocket 连接"""
        await websocket.accept()
        with self._lock:
            self._connections.add(websocket)
        log.info(f"WebSocket 连接建立 (当前连接数: {len(self._connections)})")

    async def disconnect(self, websocket: WebSocket):
        """断开 WebSocket 连接"""
        with self._lock:
            self._connections.discard(websocket)
        log.info(f"WebSocket 连接断开 (当前连接数: {len(self._connections)})")

    async def broadcast(self, message: Dict[str, Any]):
        """广播消息到所有连接的客户端"""
        data = json.dumps(message, ensure_ascii=False)
        disconnected: List[WebSocket] = []

        with self._lock:
            connections = list(self._connections)

        for ws in connections:
            try:
                await ws.send_text(data)
            except Exception:
                disconnected.append(ws)

        # 清理断开的连接
        if disconnected:
            with self._lock:
                for ws in disconnected:
                    self._connections.discard(ws)

    async def send_personal(self, message: Dict[str, Any], websocket: WebSocket):
        """向特定客户端发送消息"""
        try:
            await websocket.send_text(json.dumps(message, ensure_ascii=False))
        except Exception as e:
            log.debug(f"WebSocket 单播失败: {e}")

    @property
    def active_connections(self) -> int:
        with self._lock:
            return len(self._connections)


# 全局 WebSocket 管理器
ws_manager = WebSocketManager()


def broadcast_pending(data: Dict[str, Any]):
    """
    同步广播待确认消息通知 (可从任意线程调用)。
    data: {"contact", "message", "reply", "timestamp"}
    """
    if not HAS_FASTAPI:
        return

    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            asyncio.create_task(
                ws_manager.broadcast({"type": "pending", "data": data})
            )
        else:
            # 在新线程中运行
            def _run():
                new_loop = asyncio.new_event_loop()
                asyncio.set_event_loop(new_loop)
                new_loop.run_until_complete(
                    ws_manager.broadcast({"type": "pending", "data": data})
                )

            threading.Thread(target=_run, daemon=True).start()
    except RuntimeError:
        # 无事件循环
        def _run():
            new_loop = asyncio.new_event_loop()
            asyncio.set_event_loop(new_loop)
            new_loop.run_until_complete(
                ws_manager.broadcast({"type": "pending", "data": data})
            )

        threading.Thread(target=_run, daemon=True).start()
