# -*- coding: utf-8 -*-
"""
MCP Host (Agent ����) (Task 3.3)
��Ϊ MCP Client �� wxauto-mcp Server ͨ��,
�� Agent �������������
"""

import asyncio
import json
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional

from utils.logger import log

try:
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client
    HAS_MCP = True
except ImportError:
    HAS_MCP = False


class MCPHost:
    """
    MCP Host �ͻ��ˡ�
    ͨ�� stdio ���������� wxauto-mcp Server,
    �ṩͳһ�� Tool ���ýӿڡ�
    """

    def __init__(self):
        self._session: Optional[ClientSession] = None
        self._read = None
        self._write = None
        self._process: Optional[subprocess.Popen] = None
        self._tools: List[Dict] = []
        self._connected = False
        self._lock = threading.Lock()

    def connect(self) -> bool:
        """���� wxauto-mcp Server (ͬ����װ)"""
        if not HAS_MCP:
            log.warning("MCP SDK ������, MCP Host �޷����� Server")
            return False

        try:
            asyncio.get_event_loop()
        except RuntimeError:
            # ���¼�ѭ��ʱ�������߳�����
            result = [False]

            def _run():
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                result[0] = loop.run_until_complete(self._async_connect())

            t = threading.Thread(target=_run, daemon=True)
            t.start()
            t.join(timeout=10)
            return result[0]

        # �����¼�ѭ��
        try:
            return asyncio.get_event_loop().run_until_complete(self._async_connect())
        except Exception as e:
            log.error(f"MCP ����ʧ��: {e}")
            return False

    async def _async_connect(self) -> bool:
        """�첽���� MCP Server"""
        try:
            # ͨ�� stdio �������� mcp server ����
            server_params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "mcp_server.wxauto_mcp_server"],
            )

            async with stdio_client(server_params) as (read, write):
                self._read = read
                self._write = write

                async with ClientSession(read, write) as session:
                    self._session = session
                    await session.initialize()

                    # ��ȡ���� Tool �б�
                    tools_result = await session.list_tools()
                    self._tools = [
                        {"name": t.name, "description": t.description}
                        for t in tools_result.tools
                    ]
                    self._connected = True
                    log.info(f"MCP Host ������ Server, ���� Tools: {len(self._tools)}")
                    return True
        except Exception as e:
            log.error(f"MCP �����쳣: {e}")
            return False

    def call_tool(self, tool_name: str, arguments: dict) -> Optional[str]:
        """
        ����Զ�� MCP Tool (ͬ����װ)��

        Args:
            tool_name: Tool ����
            arguments: �����ֵ�

        Returns:
            Tool ִ�н���ı�, ʧ�ܷ��� None
        """
        if not self._connected:
            log.warning(f"MCP δ����, Tool [{tool_name}] ����ʧ��")
            return None

        with self._lock:
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    # �����߳�������
                    result = [None]

                    def _run():
                        new_loop = asyncio.new_event_loop()
                        asyncio.set_event_loop(new_loop)
                        result[0] = new_loop.run_until_complete(
                            self._async_call_tool(tool_name, arguments)
                        )

                    t = threading.Thread(target=_run, daemon=True)
                    t.start()
                    t.join(timeout=30)
                    return result[0]
                else:
                    return loop.run_until_complete(
                        self._async_call_tool(tool_name, arguments)
                    )
            except Exception as e:
                log.error(f"Tool �����쳣 [{tool_name}]: {e}")
                return None

    async def _async_call_tool(self, tool_name: str, arguments: dict) -> Optional[str]:
        """�첽 Tool ����"""
        try:
            result = await self._session.call_tool(tool_name, arguments)
            # ��ȡ�ı�����
            if result.content:
                for content in result.content:
                    if hasattr(content, "text"):
                        return content.text
            return str(result)
        except Exception as e:
            log.error(f"�첽 Tool ����ʧ�� [{tool_name}]: {e}")
            return None

    def is_connected(self) -> bool:
        return self._connected

    def get_tools(self) -> List[Dict]:
        return self._tools

    def disconnect(self):
        """�Ͽ�����"""
        self._connected = False
        if self._process:
            self._process.terminate()
        log.info("MCP Host �ѶϿ�����")

