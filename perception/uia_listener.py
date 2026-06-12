# -*- coding: utf-8 -*-
"""
UIA 事件驱动监听器 (Task 2.1)

⚠️ 已废弃: WeChat 4.0+ 使用自绘 UI (DirectUI/Qt), UIA 全面失效。
本模块在 pure_cv 感知模式下不会启动。仅保留作为 legacy 参考。

在 WeChat 3.9.x 环境中, 曾基于 Windows UI Automation 的被动触发机制,
监听微信窗口的 TextChanged 事件来替代传统 sleep 轮询。
"""

import threading
from typing import Callable, Dict, List, Optional

from utils.logger import log

# wxauto / uiautomation 需要 Windows 环境, 此处做条件导入
try:
    import uiautomation as auto
    HAS_UIA = True
except ImportError:
    HAS_UIA = False
    log.warning("uiautomation 未安装, UIA 监听不可用")


class UIAListener:
    """
    使用 AutomationEventHandler 监听微信消息窗口的文本变化事件。
    事件触发时才读取消息内容, 大幅降低跨进程 COM 调用频率。

    ⚠️ WeChat 4.0+ 中 UIA 已失效。检测到 pure_cv 模式时拒绝启动。
    """

    WECHAT_CLASS_NAMES = [
        "WeChatMainWndForPC",
        "ChatWnd",
        "ContactProfileWnd",
    ]
    MAIN_WINDOW_NAME = "微信"

    def __init__(self):
        self._running = False
        self._handlers: List[Callable[[Dict], None]] = []
        self._event_elements: List = []
        self._last_messages: Dict[str, str] = {}

    def register_handler(self, handler: Callable[[Dict], None]):
        """注册消息回调"""
        self._handlers.append(handler)

    def _is_uia_viable(self) -> bool:
        """检查 UIA 是否可用于当前环境 — WeChat 4.0+ 中永远不启动"""
        try:
            from config.settings import settings
            mode = settings.perception.get("mode", "pure_cv")
            uia_enabled = settings.perception.get("uia_enabled", False)
            if mode == "pure_cv" or not uia_enabled:
                log.info("当前为 pure_cv 感知模式, UIA 监听器静默跳过")
                return False
            return True
        except Exception:
            # 配置读取失败, 安全起见禁用
            return False

    def start(self):
        """启动 UIA 事件监听 (WeChat 4.0+ 中会自动跳过)"""
        if not self._is_uia_viable():
            return
        if not HAS_UIA:
            log.error("UIA 不可用, 监听未启动")
            return

        self._running = True
        thread = threading.Thread(
            target=self._listen_loop,
            name="uia-listener",
            daemon=True,
        )
        thread.start()
        log.info("UIA 事件监听器已启动 (被动触发模式)")

    def stop(self):
        self._running = False

    def _listen_loop(self):
        """事件驱动监听主循环"""
        wechat_window = auto.WindowControl(
            searchDepth=1,
            ClassName="WeChatMainWndForPC",
            Name="微信"
        )
        if not wechat_window.Exists(maxSearchSeconds=5):
            log.warning("未检测到微信窗口, 将在 10 秒后重试...")
            retry_count = 0
            while self._running and retry_count < 30:
                wechat_window = auto.WindowControl(
                    searchDepth=1,
                    ClassName="WeChatMainWndForPC",
                    Name="微信"
                )
                if wechat_window.Exists(maxSearchSeconds=3):
                    break
                retry_count += 1
                threading.Event().wait(10)
        if not wechat_window.Exists():
            log.error("多次重试后仍无法定位微信窗口")
            return
        log.info("已定位微信主窗口, 开始监听消息变化")
        try:
            self._subscribe_text_changed(wechat_window)
        except Exception as e:
            log.error(f"订阅 UIA 事件失败: {e}")
        while self._running:
            threading.Event().wait(1)

    def _subscribe_text_changed(self, window):
        session_list = window.ListControl(searchDepth=3, AutomationId="SessionListView")
        if not session_list.Exists(maxSearchSeconds=3):
            log.warning("未找到会话列表控件")
            session_list = window

        def on_text_changed(sender, args):
            try:
                element = sender
                if not element:
                    return
                name = element.Name or ""
                text = element.GetValuePattern().Value if element.GetValuePattern() else ""
                self._process_event(name, text)
            except Exception:
                pass

        auto.AddAutomationEventHandler(
            auto.UIA_Text_TextChangedEventId,
            session_list,
            auto.TreeScope.Subtree,
            None,
            on_text_changed,
        )
        log.info("已注册 TextChanged 事件处理器")

    def _process_event(self, name: str, text: str):
        if not text:
            return
        dedup_key = f"{name}:{text[:50]}"
        if dedup_key in self._last_messages:
            return
        self._last_messages[dedup_key] = text
        message = {
            "contact_name": name or "未知联系人",
            "content": text,
            "timestamp": None,
            "is_group": "@" in name or "群" in name,
        }
        for handler in self._handlers:
            try:
                handler(message)
            except Exception as e:
                log.error(f"消息回调异常: {e}")

    def get_all_unread(self) -> List[Dict]:
        messages = []
        if not HAS_UIA:
            return messages
        try:
            wechat_window = auto.WindowControl(
                searchDepth=1, ClassName="WeChatMainWndForPC", Name="微信"
            )
            if not wechat_window.Exists(maxSearchSeconds=3):
                return messages
            session_list = wechat_window.ListControl(searchDepth=3, AutomationId="SessionListView")
            if session_list.Exists():
                for item in session_list.GetChildren():
                    try:
                        item_name = item.Name or ""
                        unread = item.TextControl(searchDepth=2)
                        if unread and unread.Name and unread.Name.isdigit():
                            messages.append({
                                "contact_name": item_name,
                                "unread_count": int(unread.Name),
                                "is_group": "群" in item_name,
                            })
                    except Exception:
                        continue
        except Exception as e:
            log.error(f"get_all_unread 异常: {e}")
        return messages
