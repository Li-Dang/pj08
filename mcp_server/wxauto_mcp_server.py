# -*- coding: utf-8 -*-
"""
wxauto-mcp Server (Task 3.2)
���� MCP Python SDK ��װ�� MCP Server,
����ģ̬��֪�����˻�����������¶Ϊ MCP Tools��
"""

import asyncio
import json
from typing import Any, Dict, List, Optional

from utils.logger import log

try:
    from mcp.server.lowlevel import Server
    # ## REMOVED ## no longer needed in mcp 1.27
    from mcp.server.stdio import stdio_server
    HAS_MCP = True
except ImportError:
    HAS_MCP = False
    log.warning("mcp ��δ��װ, MCP Server ����ģ��ģʽ����")

from .tools import list_tools, get_tool_schema


class WxAutoMCPServer:
    """
    wxauto-mcp Server��
    ͨ�� stdio �� MCP Host ͨ��, �ṩ΢�Ųٿ���ص� Tool ���á�
    """

    def __init__(self):
        self._server: Optional[Server] = None
        self._perception_adapter = None
        self._send_engine = None
        self._wxauto_instance = None

    def register_perception(self, adapter):
        """ע���ģ̬��֪������"""
        self._perception_adapter = adapter

    def register_send_engine(self, engine):
        """ע�����˻���������"""
        self._send_engine = engine

    def serve(self):
        """���� MCP Server (stdio ģʽ)"""
        if not HAS_MCP:
            log.error("MCP SDK ������, Server �޷�����")
            return

        asyncio.run(self._async_serve())

    async def _async_serve(self):
        """�첽���� MCP Server"""
        self._server = Server("wxauto-mcp")

        # ע�� Tool List Handler
        @self._server.list_tools()
        async def handle_list_tools() -> List[Any]:
            return [self._make_tool(t) for t in list_tools()]

        # ע�� Tool Call Handler
        @self._server.call_tool()
        async def handle_call_tool(name: str, arguments: dict) -> List[Any]:
            result = await self._execute_tool(name, arguments)
            return [result]

        # ���� stdio ����
        async with stdio_server() as (read_stream, write_stream):
            log.info("wxauto-mcp Server ���ڼ��� (stdio)...")
            await self._server.run(
                read_stream,
                write_stream,
                InitializationOptions(
                    sampling={},
                    experimental={},
                ),
            )

    def _make_tool(self, tool_def: Dict[str, Any]):
        """�� Tool Schema תΪ MCP Tool ����"""
        from mcp.types import Tool
        return Tool(
            name=tool_def["name"],
            description=tool_def["description"],
            inputSchema=tool_def["inputSchema"],
        )

    async def _execute_tool(self, name: str, arguments: dict) -> Any:
        """
        ִ�� Tool ����, �ַ�������Ĵ���������
        """
        log.info(f"MCP Tool ����: {name}({json.dumps(arguments, ensure_ascii=False)[:100]})")

        try:
            if name == "perceive_messages":
                return await self._perceive_messages(arguments)
            elif name == "human_send_message":
                return await self._human_send_message(arguments)
            elif name == "get_contact_info":
                return await self._get_contact_info(arguments)
            elif name == "get_chat_context":
                return await self._get_chat_context(arguments)
            elif name == "check_wechat_status":
                return await self._check_wechat_status(arguments)
            elif name == "navigate_to_contact":
                return await self._navigate_to_contact(arguments)
            else:
                return self._text_result(f"δ֪ Tool: {name}", is_error=True)
        except Exception as e:
            log.error(f"Tool ִ���쳣 [{name}]: {e}")
            return self._text_result(f"ִ��ʧ��: {str(e)}", is_error=True)

    # ================================================================
    # Tool ʵ��
    # ================================================================

    async def _perceive_messages(self, args: dict) -> Any:
        """��ȡ΢������Ϣ"""
        contact_filter = args.get("contact_name")
        limit = args.get("limit", 10)

        if self._perception_adapter:
            messages = self._perception_adapter.get_new_messages()
        else:
            messages = []

        if contact_filter:
            messages = [m for m in messages if contact_filter in m.get("contact_name", "")]

        messages = messages[:limit]
        return self._text_result(
            json.dumps(messages, ensure_ascii=False, indent=2)
        )

    async def _human_send_message(self, args: dict) -> Any:
        """���˻�������Ϣ"""
        text = args.get("text", "")
        contact_name = args.get("contact_name", "")
        confirm = args.get("confirm_before_send", False)

        if not text or not contact_name:
            return self._text_result("ȱ�ٱ������: text �� contact_name", is_error=True)

        if confirm:
            return self._text_result(
                json.dumps({
                    "status": "pending_confirmation",
                    "contact": contact_name,
                    "text": text,
                    "message": "��Ϣ�Ѽ����ȷ�϶���, ���� Dashboard ��ȷ�Ϻ���",
                }, ensure_ascii=False)
            )

        if self._send_engine:
            success = self._send_engine.send_message(text)
            status = "sent" if success else "failed"
        else:
            success = False
            status = "no_engine"

        return self._text_result(
            json.dumps({
                "status": status,
                "contact": contact_name,
                "text_preview": text[:50],
            }, ensure_ascii=False)
        )

    async def _get_contact_info(self, args: dict) -> Any:
        """��ȡ��ϵ����Ϣ"""
        contact_name = args.get("contact_name", "")
        # ģ�ⷵ�� (ʵ����ͨ�� wxauto ��ȡ)
        return self._text_result(
            json.dumps({
                "name": contact_name,
                "remark": contact_name,
                "wxid": f"wxid_{contact_name}",
                "source": "mock",
            }, ensure_ascii=False)
        )

    async def _get_chat_context(self, args: dict) -> Any:
        """��ȡ����������"""
        contact_name = args.get("contact_name", "")
        max_msgs = args.get("max_messages", 10)
        # ģ�ⷵ�� (ʵ����ͨ�� wxauto ��ȡ)
        return self._text_result(
            json.dumps({
                "contact": contact_name,
                "messages": [],
                "count": 0,
                "source": "mock",
            }, ensure_ascii=False)
        )

    async def _check_wechat_status(self, args: dict) -> Any:
        """���΢������״̬"""
        online = False
        active_contact = None

        # ���Լ��΢�Ŵ���
        try:
            # uiautomation removed (WeChat 4.0+ UIA not available)
            wechat = auto.WindowControl(
                searchDepth=1,
                ClassName="WeChatMainWndForPC",
                Name="΢��"
            )
            online = wechat.Exists(maxSearchSeconds=2)
            if online:
                active_contact = wechat.Name
        except Exception:
            online = False

        return self._text_result(
            json.dumps({
                "online": online,
                "active_contact": active_contact or "",
            }, ensure_ascii=False)
        )

    async def _navigate_to_contact(self, args: dict) -> Any:
        """������ָ����ϵ�˵����촰��"""
        contact_name = args.get("contact_name", "")

        if self._send_engine and self._send_engine.use_bezier:
            # ͨ�� wxauto ִ�е���
            try:
                # wxauto �� ChatWith ����
                # self._wxauto_instance.ChatWith(contact_name)
                pass
            except Exception as e:
                return self._text_result(f"����ʧ��: {e}", is_error=True)

        return self._text_result(
            json.dumps({
                "status": "navigated",
                "contact": contact_name,
                "source": "mock",
            }, ensure_ascii=False)
        )

    # ================================================================
    # ��������
    # ================================================================

    def _text_result(self, text: str, is_error: bool = False) -> Any:
        """���� MCP TextContent ���"""
        try:
            from mcp.types import TextContent
            return TextContent(type="text", text=text)
        except ImportError:
            # MCP SDK ������ʱ�Ľ���
            return {"type": "text", "text": text}


