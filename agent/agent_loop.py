# -*- coding: utf-8 -*-
"""
Agent 主循环 (Task 3.5)
串联 感知 → 策略路由 → LLM → 拟人化发送 的完整消息处理流水线。
"""

import queue
import threading
import time
from typing import Optional

from utils.logger import log


class AgentLoop:
    """
    Agent 核心消息处理循环。
    消费感知适配器产生的新消息, 按策略路由处理。
    """

    def __init__(
        self,
        mcp_host,
        llm_client,
        ctx_mgr,
        policy_router,
        state_machine,
    ):
        self._mcp_host = mcp_host
        self._llm_client = llm_client
        self._ctx_mgr = ctx_mgr
        self._policy_router = policy_router
        self._state_machine = state_machine

        # 感知适配器引用 (在 run() 中获取)
        self._perception_adapter = None
        self._send_engine = None

        # 在线控制
        self._running = False
        self._paused = False

        # 速率限制
        self._send_timestamps: list = []  # 最近发送时间戳
        from config.settings import settings
        self._rate_limit = settings.safety.get("rate_limit_per_minute", 20)

        # 联系人切换追踪 (用于清理旧上下文)
        self._last_processed_contact: str = ""

    def set_perception(self, adapter):
        """注入感知适配器 (同时注入到状态机, 供 Dashboard 审批发送使用)"""
        self._perception_adapter = adapter
        if self._state_machine:
            self._state_machine.set_perception(adapter)

    def set_send_engine(self, engine):
        """注入发送引擎"""
        self._send_engine = engine

    def run(self):
        """启动消息处理主循环"""
        self._running = True
        log.info("Agent 消息处理循环已启动")

        # 等待感知适配器就绪
        time.sleep(2)

        while self._running:
            try:
                if self._paused:
                    time.sleep(1)
                    continue

                self._tick()
            except Exception as e:
                log.error(f"Agent 循环异常: {e}", exc_info=True)
                time.sleep(2)

    def _tick(self):
        """单次消息处理 Tick"""
        if not self._perception_adapter:
            return

        # 获取新消息
        messages = self._perception_adapter.get_new_messages(timeout=1.0)
        if not messages:
            return

        for msg in messages:
            self._process_message(msg)

    def _process_message(self, msg: dict):
        """
        处理单条消息的完整流水线:
        1. 提取消息信息
        2. 策略路由判定
        3. 调用 LLM 生成回复 (auto/confirm 模式)
        4. 根据结果发送或存待确认队列
        """
        contact_name = msg.get("contact_name", "未知")
        content = msg.get("content", "")
        is_group = msg.get("is_group", False)
        source = msg.get("source", "uia")

        if not content or not content.strip():
            return

        # 标题栏未识别到联系人名: 说明微信在会话列表页, 不是具体聊天, 跳过
        if contact_name in ("未知联系人", "未知", ""):
            return

        # 联系人切换: 清理新联系人的旧上下文, 避免 LLM 看到不相关历史
        if contact_name != self._last_processed_contact:
            if self._last_processed_contact:
                log.info(f"联系人切换: {self._last_processed_contact} → {contact_name}, 清理上下文")
            self._ctx_mgr.clear(contact_name)
            self._last_processed_contact = contact_name

        log.info(f"[消息] {contact_name}: {content[:60]}... (来源:{source})")

        # ---- 消重: context manager 内已见过? ----
        last = self._ctx_mgr.get_last_message(contact_name)
        if last and last.get("content") == content:
            return  # 重复消息

        # ---- 1. 安全过滤 ----
        from config.settings import settings
        reject_words = settings.safety.get("reject_keywords", [])
        for kw in reject_words:
            if kw in content:
                log.info(f"[拒绝] {contact_name}: 命中拒绝词 '{kw}'")
                return  # 直接忽略

        blacklist = settings.safety.get("blacklist_keywords", [])
        is_sensitive = any(kw in content for kw in blacklist)

        # ---- 2. 记录到上下文 ----
        self._ctx_mgr.add_message(contact_name, "user", content)

        # ---- 3. 策略路由 ----
        action, needs_confirm = self._policy_router.route(contact_name, is_group)

        log.info(f"[路由] {contact_name} → {action} (确认={needs_confirm})")

        if action == "ignore":
            return

        # 敏感消息强制转确认模式
        if is_sensitive and needs_confirm is False:
            needs_confirm = True
            log.info(f"[安全] {contact_name}: 敏感消息强制转确认模式")

        # ---- 4. 调用 LLM 生成回复 ----
        if not self._llm_client.is_available:
            log.warning("LLM 不可用, 跳过回复生成")
            return

        context = self._ctx_mgr.get_context(contact_name)
        reply = self._llm_client.generate_reply(
            message=content,
            contact_name=contact_name,
            context=context,
        )

        if not reply:
            log.warning(f"[LLM] 回复生成失败: {contact_name}")
            return

        # ---- 5. 敏感词检查 (回复内容) ----
        if not self._llm_client.check_safety(reply, blacklist):
            needs_confirm = True
            log.info(f"[安全] 回复内容命中敏感词, 转为确认模式")

        # ---- 6. 分流处理 ----
        if needs_confirm and action != "ignore":
            # 存入待确认队列
            self._state_machine.create_pending(
                contact_name=contact_name,
                message_content=content,
                reply_content=reply,
                is_group=is_group,
            )
            log.info(f"[待确认] {contact_name}: {reply[:50]}...")

            # 通过 WebSocket 推送通知
            self._notify_dashboard(contact_name, content, reply)
        else:
            # 全自动发送
            self._auto_send(contact_name, reply)

    def _auto_send(self, contact_name: str, reply: str):
        """全自动拟人化发送"""
        # 速率限制
        if not self._check_rate_limit():
            log.warning("速率限制触发, 稍后再发")
            # 重新加入待确认队列
            self._state_machine.create_pending(
                contact_name=contact_name,
                message_content="(速率限制暂存)",
                reply_content=reply,
            )
            return

        # 获取输入框坐标
        input_pos = None
        if self._perception_adapter:
            input_pos = self._perception_adapter.get_input_box_position()

        if self._send_engine:
            success = self._send_engine.send_message(
                reply, input_box_position=input_pos
            )
        else:
            success = False
            log.warning("发送引擎未就绪")

        # 记录到上下文
        self._ctx_mgr.add_message(contact_name, "assistant", reply)

        # 更新状态
        status = "sent" if success else "failed"
        self._state_machine.create_sent_log(
            contact_name=contact_name,
            reply_content=reply,
            status=status,
        )

        log.info(f"[{'已发送' if success else '发送失败'}] {contact_name}: {reply[:50]}...")

    def _check_rate_limit(self) -> bool:
        """检查发送速率限制"""
        now = time.time()
        window = 60.0  # 1 分钟窗口

        # 清理过期记录
        self._send_timestamps = [t for t in self._send_timestamps if now - t < window]

        if len(self._send_timestamps) >= self._rate_limit:
            return False

        self._send_timestamps.append(now)
        return True

    def _notify_dashboard(
        self,
        contact_name: str,
        message_content: str,
        reply_content: str,
    ):
        """通过 WebSocket 向 Dashboard 推送待确认消息通知"""
        try:
            from dashboard.websocket import broadcast_pending
            broadcast_pending({
                "contact": contact_name,
                "message": message_content,
                "reply": reply_content,
                "timestamp": time.time(),
            })
        except Exception as e:
            log.debug(f"Dashboard 通知失败 (可能未启动): {e}")

    def pause(self):
        """暂停消息处理"""
        self._paused = True
        log.info("Agent 已暂停")

    def resume(self):
        self._paused = False
        log.info("Agent 已恢复")

    def stop(self):
        self._running = False
        log.info("Agent 循环已停止")
