# -*- coding: utf-8 -*-
"""
wxauto 桥接模块
将 wxauto.WeChat 的高层 API 接入 Agent 的感知与发送流水线。
这是之前"缺失但已留接口"的主要部分，现在正式接入。
"""

import threading
import time
from typing import Callable, Dict, List, Optional

from utils.logger import log

try:
    from wxauto import WeChat
    HAS_WXAUTO = True
except ImportError:
    HAS_WXAUTO = False
    log.warning("wxauto 未安装, 桥接模块不可用")


class WxAutoBridge:
    """
    wxauto 桥接层。
    封装 wxauto.WeChat 的常用 API, 提供统一接口给 Agent 调用。
    """

    def __init__(self):
        self._wx: Optional[WeChat] = None
        self._initialized = False
        self._listening = False
        self._handlers: List[Callable] = []

    def initialize(self) -> bool:
        """初始化 wxauto 连接"""

        # WeChat 4.0+ 检查: Pure CV 模式下 wxauto 不可用 (UIA 失效)
        try:
            from config.settings import settings
            mode = settings.perception.get("mode", "pure_cv")
            if mode == "pure_cv":
                log.warning("wxauto 桥接在 pure_cv 模式下不可用 (UIA 已失效)")
                return False
        except Exception:
            pass

        if not HAS_WXAUTO:
            log.error("wxauto 不可用")
            return False

        try:
            self._wx = WeChat()
            self._initialized = True
            log.info("wxauto 桥接已初始化")
            return True
        except Exception as e:
            log.error(f"wxauto 初始化失败: {e} (请确认微信已登录且在桌面可见)")
            return False

    # ---- 消息感知 ----

    def get_all_messages(self) -> List[Dict]:
        """获取所有会话的最新消息 (对应 MCP Tool: perceive_messages)"""
        if not self._wx:
            return []

        messages = []
        try:
            # wxauto 的 GetAllMessage 返回未读消息字典
            # key=联系人名, value=消息列表
            raw = self._wx.GetAllMessage()
            if raw:
                for contact_name, msgs in raw.items():
                    for msg in msgs:
                        messages.append({
                            "contact_name": contact_name,
                            "content": msg if isinstance(msg, str) else str(msg),
                            "is_group": self._is_group(contact_name),
                            "source": "wxauto",
                        })
        except Exception as e:
            log.error(f"GetAllMessage 失败: {e}")
        return messages

    def get_session_list(self) -> List[str]:
        """获取当前微信会话列表"""
        if not self._wx:
            return []
        try:
            sessions = self._wx.GetSessionList()
            return sessions if sessions else []
        except Exception as e:
            log.error(f"GetSessionList 失败: {e}")
            return []

    def get_chat_messages(
        self, contact_name: str, count: int = 10
    ) -> List[Dict]:
        """获取与指定联系人的最近聊天记录"""
        if not self._wx:
            return []
        try:
            msgs = self._wx.GetAllMessage(session=contact_name)
            if not msgs:
                return []
            result = []
            contact_msgs = msgs.get(contact_name, [])
            for msg in contact_msgs[-count:]:
                result.append({
                    "contact_name": contact_name,
                    "content": msg if isinstance(msg, str) else str(msg),
                    "is_group": self._is_group(contact_name),
                })
            return result
        except Exception as e:
            log.error(f"GetAllMessage({contact_name}) 失败: {e}")
            return []

    # ---- 导航与发送 ----

    def navigate_to(self, contact_name: str) -> bool:
        """导航到指定联系人的聊天窗口"""
        if not self._wx:
            return False
        try:
            self._wx.ChatWith(contact_name)
            time.sleep(0.5)  # 等待窗口切换
            return True
        except Exception as e:
            log.error(f"ChatWith({contact_name}) 失败: {e}")
            return False

    def send_message(self, contact_name: str, text: str) -> bool:
        """
        通过 wxauto 直接发送消息 (用于降级模式, 不经过拟人化引擎)。
        注意: 正式生产请使用 humanizer.send_engine 以规避行为风控。
        """
        if not self._wx:
            return False
        try:
            self._wx.SendMsg(text)
            return True
        except Exception as e:
            log.error(f"SendMsg 失败: {e}")
            return False

    # ---- 联系人 ----

    def get_contact_info(self, contact_name: str) -> Optional[Dict]:
        """获取联系人信息"""
        if not self._wx:
            return None
        try:
            # wxauto 暂不提供直接查询接口, 从会话列表匹配
            sessions = self._wx.GetSessionList()
            if sessions and contact_name in sessions:
                return {
                    "name": contact_name,
                    "remark": contact_name,
                    "is_group": self._is_group(contact_name),
                }
            return None
        except Exception:
            return None

    # ---- 状态检查 ----

    def is_wechat_running(self) -> bool:
        """检查微信是否可连通"""
        if not self._initialized:
            return False
        try:
            sessions = self._wx.GetSessionList()
            return sessions is not None
        except Exception:
            return False

    @property
    def is_initialized(self) -> bool:
        return self._initialized

    # ---- 辅助 ----

    @staticmethod
    def _is_group(name: str) -> bool:
        """判断是否为群聊"""
        return "群" in name or (len(name) > 10 and "、" in name)


# 全局单例
wxauto_bridge = WxAutoBridge()
