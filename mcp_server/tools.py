# -*- coding: utf-8 -*-
"""
MCP Tool 定义 (Task 3.2)
将多模态感知与拟人化发送能力封装为标准 MCP Tools。
"""

from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# Tool Schema 定义 (遵循 MCP 协议规范)
# ---------------------------------------------------------------------------

TOOLS_SCHEMA = [
    {
        "name": "perceive_messages",
        "description": "获取微信中当前联系人的新消息。返回消息列表, 每条消息包含发送者、内容和时间。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "contact_name": {
                    "type": "string",
                    "description": "可选, 指定联系人姓名进行过滤",
                },
                "limit": {
                    "type": "integer",
                    "description": "最大返回消息数量, 默认 10",
                    "default": 10,
                },
            },
        },
    },
    {
        "name": "human_send_message",
        "description": "以拟人化方式向指定联系人发送消息。使用贝塞尔鼠标+剪贴板, 避免机器特征。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "要发送的消息内容 (纯文本)",
                },
                "contact_name": {
                    "type": "string",
                    "description": "收件联系人姓名",
                },
                "confirm_before_send": {
                    "type": "boolean",
                    "description": "是否在发送前请求人工确认, 默认 false",
                    "default": False,
                },
            },
            "required": ["text", "contact_name"],
        },
    },
    {
        "name": "get_contact_info",
        "description": "获取指定联系人的详细信息, 包括备注名、微信号、头像路径等。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "contact_name": {
                    "type": "string",
                    "description": "联系人姓名或备注名",
                },
            },
            "required": ["contact_name"],
        },
    },
    {
        "name": "get_chat_context",
        "description": "获取与指定联系人的最近聊天上下文, 用于 AI 理解对话历史。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "contact_name": {
                    "type": "string",
                    "description": "联系人姓名",
                },
                "max_messages": {
                    "type": "integer",
                    "description": "最大获取消息数, 默认 10",
                    "default": 10,
                },
            },
            "required": ["contact_name"],
        },
    },
    {
        "name": "check_wechat_status",
        "description": "检查微信客户端运行状态, 返回是否在线、当前活动会话等信息。",
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "navigate_to_contact",
        "description": "在微信中导航到指定联系人的聊天窗口。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "contact_name": {
                    "type": "string",
                    "description": "目标联系人姓名",
                },
            },
            "required": ["contact_name"],
        },
    },
]


def list_tools() -> List[Dict[str, Any]]:
    """返回所有可用 MCP Tool 的 Schema"""
    return TOOLS_SCHEMA


def get_tool_schema(tool_name: str) -> Optional[Dict[str, Any]]:
    """获取指定 Tool 的 Schema"""
    for tool in TOOLS_SCHEMA:
        if tool["name"] == tool_name:
            return tool
    return None
