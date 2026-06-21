# -*- coding: utf-8 -*-
"""
消息状态机 (Task 4.2)
管理消息从 Pending 到最终状态的转换。
"""

from enum import Enum
from typing import Any, Dict, List, Optional

from utils.logger import log
from .db import db


class MessageStatus(str, Enum):
    """消息状态枚举"""
    PENDING = "pending"       # 待人工确认
    APPROVED = "approved"     # 已批准, 等待发送
    EDITED = "edited"         # 已编辑, 等待发送
    REJECTED = "rejected"     # 已拒绝
    SENT = "sent"             # 已发送
    FAILED = "failed"         # 发送失败
    SENDING = "sending"       # 发送中


# 合法状态转换
VALID_TRANSITIONS = {
    MessageStatus.PENDING:  {MessageStatus.APPROVED, MessageStatus.EDITED, MessageStatus.REJECTED, MessageStatus.SENDING},
    MessageStatus.APPROVED: {MessageStatus.SENDING, MessageStatus.REJECTED},
    MessageStatus.EDITED:   {MessageStatus.SENDING, MessageStatus.REJECTED},
    MessageStatus.SENDING:  {MessageStatus.SENT, MessageStatus.FAILED},
    MessageStatus.SENT:     set(),
    MessageStatus.FAILED:   {MessageStatus.SENDING},  # 可重试
    MessageStatus.REJECTED: set(),
}


class StateMachine:
    """
    消息状态机。
    控制 Pending → ... → Sent 的合法转换, 持久化到 SQLite。
    """

    def __init__(self):
        db.initialize()
        self._send_engine = None
        self._perception_adapter = None

    def set_send_engine(self, engine):
        self._send_engine = engine

    def set_perception(self, adapter):
        self._perception_adapter = adapter

    # ---- 创建 ----

    def create_pending(
        self,
        contact_name: str,
        message_content: str,
        reply_content: str,
        is_group: bool = False,
    ) -> str:
        """创建待确认消息"""
        return db.create_pending(
            contact_name=contact_name,
            message_content=message_content,
            reply_content=reply_content,
            is_group=is_group,
        )

    # ---- 状态查询 ----

    def get_pending_messages(
        self,
        contact_name: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict]:
        """获取待确认消息列表"""
        return db.get_pending_messages(contact_name=contact_name, limit=limit)

    def get_pending_count(self) -> int:
        """获取待确认数量"""
        return db.get_pending_count()

    def get_contact_list(self) -> List[str]:
        """获取有待确认消息的联系人列表"""
        return db.get_pending_contacts()

    # ---- 操作 ----

    def approve(self, msg_id: str):
        """批准发送 (使用 AI 原文)"""
        self._transition(msg_id, MessageStatus.APPROVED)
        return self.get_pending_by_id(msg_id)

    def edit_and_approve(self, msg_id: str, edited_text: str):
        """编辑后批准发送"""
        db.update_pending_status(
            msg_id,
            status=MessageStatus.EDITED.value,
            edited_reply=edited_text,
        )
        return self.get_pending_by_id(msg_id)

    def reject(self, msg_id: str):
        """拒绝发送"""
        self._transition(msg_id, MessageStatus.REJECTED)

    def retry(self, msg_id: str):
        """重试发送 (仅对 FAILED 状态)"""
        msg = db.get_pending_by_id(msg_id)
        if msg and msg["status"] == MessageStatus.FAILED.value:
            self._transition(msg_id, MessageStatus.SENDING)

    def regenerate(self, msg_id: str, new_reply: str):
        """重新生成 AI 回复 (由 Dashboard 触发)"""
        msg = db.get_pending_by_id(msg_id)
        if msg:
            db.update_pending_status(
                msg_id,
                status=MessageStatus.PENDING.value,
                edited_reply=new_reply,
            )

    # ---- 发送 ----

    def send_approved(
        self,
        msg_id: str,
        contact_name: str,
        reply_text: str,
    ) -> bool:
        """发送已批准/编辑过的消息"""
        self._transition(msg_id, MessageStatus.SENDING)

        # 获取输入框坐标
        input_pos = None
        if self._perception_adapter:
            input_pos = self._perception_adapter.get_input_box_position()

        if self._send_engine:
            success = self._send_engine.send_message(
                reply_text, input_box_position=input_pos
            )
        else:
            success = False

        final_status = MessageStatus.SENT if success else MessageStatus.FAILED
        self._transition(msg_id, final_status)

        # 同时记录发送历史
        self.create_sent_log(contact_name, reply_text, final_status.value)
        return success

    def create_sent_log(self, contact_name: str, reply_content: str, status: str):
        """记录发送日志"""
        return db.create_sent_log(
            contact_name=contact_name,
            reply_content=reply_content,
            status=status,
        )

    def get_send_history(self, contact_name: Optional[str] = None, limit: int = 50) -> List[Dict]:
        """获取发送历史"""
        return db.get_send_history(contact_name=contact_name, limit=limit)

    # ---- 内部 ----

    def _transition(self, msg_id: str, new_status: MessageStatus):
        """执行状态转换, 带合法性校验"""
        old = self._get_status(msg_id)
        if old is None:
            return

        # 检查转换合法性
        if old in VALID_TRANSITIONS and new_status in VALID_TRANSITIONS[old]:
            edited = None
            if new_status == MessageStatus.EDITED:
                edited = db.get_pending_by_id(msg_id).get("edited_reply") if msg_id else None
            db.update_pending_status(msg_id, new_status.value, edited)
        else:
            log.warning(
                f"非法状态转换: {msg_id} {old.value} → {new_status.value}, 已阻止"
            )

    def _get_status(self, msg_id: str) -> Optional[MessageStatus]:
        """获取当前状态"""
        msg = db.get_pending_by_id(msg_id)
        if not msg:
            return None
        try:
            return MessageStatus(msg["status"])
        except ValueError:
            return None

    def get_pending_by_id(self, msg_id: str) -> Optional[Dict]:
        return db.get_pending_by_id(msg_id)
