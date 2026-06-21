# -*- coding: utf-8 -*-
"""
FastAPI 后端 API (Task 4.3)
提供待确认消息列表、操作处理及 WebSocket 实时推送。
"""

import asyncio
import json
import time
from typing import Dict, List, Optional

from utils.logger import log

try:
    from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect, Query
    from fastapi.staticfiles import StaticFiles
    from fastapi.middleware.cors import CORSMiddleware
    from pydantic import BaseModel
    HAS_FASTAPI = True
except ImportError:
    HAS_FASTAPI = False

from policy.db import db
from policy.state_machine import StateMachine, MessageStatus
from dashboard.websocket import ws_manager

# 全局 state_machine (由 main.py 注入)
_state_machine: Optional[StateMachine] = None


def set_state_machine(sm: StateMachine):
    global _state_machine
    _state_machine = sm


# ---- Pydantic Models ----

class ActionRequest(BaseModel):
    msg_id: str
    action: str  # approve / edit / reject / regenerate
    edited_text: Optional[str] = None


class MessageResponse(BaseModel):
    id: str
    contact_name: str
    message_content: str
    reply_content: str
    edited_reply: Optional[str] = None
    is_group: bool
    status: str
    created_at: float


class StatusResponse(BaseModel):
    status: str
    message: str
    data: Optional[Dict] = None


def create_app() -> FastAPI:
    """创建 FastAPI 应用 (可被 main.py 调用)"""
    if not HAS_FASTAPI:
        raise ImportError("fastapi 未安装, 无法创建 Dashboard")

    app = FastAPI(
        title="微信AI回复Agent - Dashboard",
        version="1.0.0",
        docs_url=None,  # 生产环境关闭 Swagger
        redoc_url=None,
    )

    # CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ---- REST API ----

    @app.get("/api/health")
    async def health_check():
        return {
            "status": "ok",
            "timestamp": time.time(),
            "agent": "WeChat Auto AI Reply Agent",
        }

    @app.get("/api/pending")
    async def get_pending(
        contact_name: Optional[str] = Query(None),
        limit: int = Query(50, ge=1, le=200),
    ):
        """获取待确认消息列表"""
        messages = db.get_pending_messages(
            contact_name=contact_name,
            limit=limit,
        )
        # 转为响应格式
        return [
            {
                "id": m["id"],
                "contact_name": m["contact_name"],
                "message_content": m["message_content"],
                "reply_content": m["reply_content"],
                "edited_reply": m.get("edited_reply"),
                "is_group": bool(m["is_group"]),
                "status": m["status"],
                "created_at": m["created_at"],
            }
            for m in messages
        ]

    @app.get("/api/pending/contacts")
    async def get_pending_contacts():
        """获取有待确认消息的联系人列表"""
        contacts = db.get_pending_contacts()
        return contacts

    @app.get("/api/pending/count")
    async def get_pending_count():
        """获取待确认消息总数"""
        return {"count": db.get_pending_count()}

    @app.post("/api/action")
    async def handle_action(req: ActionRequest):
        """处理用户操作: approve / edit / reject / regenerate"""
        if not _state_machine:
            raise HTTPException(status_code=503, detail="状态机未就绪")

        msg = db.get_pending_by_id(req.msg_id)
        if not msg:
            raise HTTPException(status_code=404, detail="消息不存在")

        try:
            if req.action == "approve":
                _state_machine.approve(req.msg_id)
                # 触发发送 (在线程池中执行, 不阻塞事件循环)
                reply_text = msg["reply_content"]
                loop = asyncio.get_event_loop()
                success = await loop.run_in_executor(
                    None,
                    _state_machine.send_approved,
                    req.msg_id,
                    msg["contact_name"],
                    reply_text,
                )
                return {
                    "status": "sent" if success else "failed",
                    "message": "已发送" if success else "发送失败",
                }

            elif req.action == "edit":
                if not req.edited_text:
                    raise HTTPException(status_code=400, detail="缺少编辑文本")
                _state_machine.edit_and_approve(req.msg_id, req.edited_text)
                loop = asyncio.get_event_loop()
                success = await loop.run_in_executor(
                    None,
                    _state_machine.send_approved,
                    req.msg_id,
                    msg["contact_name"],
                    req.edited_text,
                )
                return {
                    "status": "sent" if success else "failed",
                    "message": "已编辑发送" if success else "发送失败",
                }

            elif req.action == "reject":
                _state_machine.reject(req.msg_id)
                return {"status": "rejected", "message": "已拒绝"}

            elif req.action == "regenerate":
                # 触发 AI 重新生成 (由外部调用 LLM)
                # 这里标记为 pending 等待 Agent 循环重新处理
                from policy.db import db
                db.update_pending_status(req.msg_id, "pending")
                return {"status": "pending", "message": "已标记重新生成"}

            else:
                raise HTTPException(status_code=400, detail=f"未知操作: {req.action}")

        except Exception as e:
            log.error(f"操作执行失败 [{req.action}]: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    @app.get("/api/history")
    async def get_history(
        contact_name: Optional[str] = Query(None),
        limit: int = Query(50),
    ):
        """获取发送历史"""
        history = db.get_send_history(contact_name=contact_name, limit=limit)
        return history

    @app.get("/api/stats")
    async def get_stats():
        """获取统计信息"""
        pending = db.get_pending_count()
        sent = db.get_pending_count()  # 简化: 实际应查 send_history
        return {
            "pending": pending,
            "total_today": 0,  # 可在后续版本中实现
        }

    @app.get("/api/policy")
    async def get_policy():
        """获取当前策略模式"""
        from config.settings import settings
        from policy.policy_router import PolicyRouter
        router = PolicyRouter()
        return {
            "mode": settings.reply_policy,
            "default_action": settings.default_action,
            "rules": router.get_rules(),
        }

    # ---- WebSocket ----

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket):
        await ws_manager.connect(websocket)
        try:
            while True:
                # 保持连接, 接收客户端心跳
                data = await websocket.receive_text()
                if data == "ping":
                    await websocket.send_text(json.dumps({"type": "pong"}))
        except WebSocketDisconnect:
            await ws_manager.disconnect(websocket)
        except Exception:
            await ws_manager.disconnect(websocket)

    # ---- 静态文件 ----
    from pathlib import Path
    static_dir = Path(__file__).parent / "static"
    if static_dir.exists():
        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="static")

    return app
