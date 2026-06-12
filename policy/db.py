# -*- coding: utf-8 -*-
"""
SQLite 数据库模块 (Task 4.2)
管理消息状态: Pending → Approved/Edited/Rejected → Sent/Failed
"""

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

from utils.logger import log


class Database:
    """SQLite 数据库封装, 线程安全"""

    _instance: Optional["Database"] = None
    _lock = threading.Lock()

    def __new__(cls) -> "Database":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if hasattr(self, "_initialized"):
            return
        self._initialized = True
        self._conn: Optional[sqlite3.Connection] = None
        self._db_path: str = ""

    def initialize(self, db_path: str = "data/agent.db"):
        """初始化数据库连接并创建表"""
        self._db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")

        self._create_tables()
        log.info(f"数据库已初始化: {db_path}")

    def _create_tables(self):
        """创建所有表结构"""
        with self._conn:
            # 待确认消息表
            self._conn.execute("""
                CREATE TABLE IF NOT EXISTS pending_messages (
                    id TEXT PRIMARY KEY,
                    contact_name TEXT NOT NULL,
                    message_content TEXT NOT NULL,
                    reply_content TEXT NOT NULL,
                    edited_reply TEXT,
                    is_group INTEGER DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'pending',
                    -- status: pending / approved / edited / rejected / sent / failed
                    created_at REAL NOT NULL,
                    updated_at REAL
                )
            """)

            # 发送历史表
            self._conn.execute("""
                CREATE TABLE IF NOT EXISTS send_history (
                    id TEXT PRIMARY KEY,
                    contact_name TEXT NOT NULL,
                    reply_content TEXT NOT NULL,
                    status TEXT NOT NULL,
                    -- status: sent / failed
                    created_at REAL NOT NULL
                )
            """)

            # 联系人会话上下文表 (可选持久化)
            self._conn.execute("""
                CREATE TABLE IF NOT EXISTS chat_context (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    contact_name TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    timestamp REAL NOT NULL
                )
            """)

            # 索引
            self._conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_pending_status
                ON pending_messages(status)
            """)
            self._conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_pending_contact
                ON pending_messages(contact_name)
            """)
            self._conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_chat_context_contact
                ON chat_context(contact_name)
            """)

    # ---- Pending Messages CRUD ----

    def create_pending(
        self,
        contact_name: str,
        message_content: str,
        reply_content: str,
        is_group: bool = False,
    ) -> str:
        """创建一条待确认消息, 返回消息 ID"""
        msg_id = str(uuid.uuid4())[:12]
        now = time.time()

        with self._lock:
            self._conn.execute(
                """INSERT INTO pending_messages
                   (id, contact_name, message_content, reply_content, is_group, status, created_at)
                   VALUES (?, ?, ?, ?, ?, 'pending', ?)""",
                (msg_id, contact_name, message_content, reply_content, int(is_group), now),
            )
            self._conn.commit()

        log.debug(f"创建待确认消息: {msg_id} ({contact_name})")
        return msg_id

    def get_pending_messages(
        self,
        contact_name: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """获取待确认消息列表"""
        with self._lock:
            if contact_name:
                rows = self._conn.execute(
                    """SELECT * FROM pending_messages
                       WHERE status = 'pending' AND contact_name = ?
                       ORDER BY created_at DESC LIMIT ?""",
                    (contact_name, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """SELECT * FROM pending_messages
                       WHERE status = 'pending'
                       ORDER BY created_at DESC LIMIT ?""",
                    (limit,),
                ).fetchall()

        return [dict(row) for row in rows]

    def get_pending_by_id(self, msg_id: str) -> Optional[Dict[str, Any]]:
        """获取单条待确认消息"""
        row = self._conn.execute(
            "SELECT * FROM pending_messages WHERE id = ?",
            (msg_id,),
        ).fetchone()
        return dict(row) if row else None

    def update_pending_status(
        self,
        msg_id: str,
        status: str,
        edited_reply: Optional[str] = None,
    ):
        """更新待确认消息状态"""
        now = time.time()
        with self._lock:
            if edited_reply:
                self._conn.execute(
                    """UPDATE pending_messages
                       SET status = ?, edited_reply = ?, updated_at = ?
                       WHERE id = ?""",
                    (status, edited_reply, now, msg_id),
                )
            else:
                self._conn.execute(
                    """UPDATE pending_messages
                       SET status = ?, updated_at = ?
                       WHERE id = ?""",
                    (status, now, msg_id),
                )
            self._conn.commit()

        log.info(f"消息状态更新: {msg_id} → {status}")

    def get_pending_count(self) -> int:
        """获取待确认消息数量"""
        row = self._conn.execute(
            "SELECT COUNT(*) as cnt FROM pending_messages WHERE status = 'pending'"
        ).fetchone()
        return row["cnt"] if row else 0

    def get_pending_contacts(self) -> List[str]:
        """获取有待确认消息的联系人列表"""
        rows = self._conn.execute(
            """SELECT DISTINCT contact_name FROM pending_messages
               WHERE status = 'pending' ORDER BY MAX(created_at) DESC"""
        ).fetchall()
        return [row["contact_name"] for row in rows]

    def delete_pending(self, msg_id: str):
        """删除待确认消息"""
        with self._lock:
            self._conn.execute(
                "DELETE FROM pending_messages WHERE id = ?",
                (msg_id,),
            )
            self._conn.commit()

    # ---- Send History ----

    def create_sent_log(
        self,
        contact_name: str,
        reply_content: str,
        status: str = "sent",
    ) -> str:
        """记录发送历史"""
        log_id = str(uuid.uuid4())[:12]
        now = time.time()

        with self._lock:
            self._conn.execute(
                """INSERT INTO send_history
                   (id, contact_name, reply_content, status, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (log_id, contact_name, reply_content, status, now),
            )
            self._conn.commit()
        return log_id

    def get_send_history(
        self,
        contact_name: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict]:
        """获取发送历史"""
        with self._lock:
            if contact_name:
                rows = self._conn.execute(
                    """SELECT * FROM send_history
                       WHERE contact_name = ?
                       ORDER BY created_at DESC LIMIT ?""",
                    (contact_name, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """SELECT * FROM send_history
                       ORDER BY created_at DESC LIMIT ?""",
                    (limit,),
                ).fetchall()
        return [dict(row) for row in rows]

    # ---- Cleanup ----

    def cleanup_old_logs(self, retention_days: int = 30):
        """清理过期日志"""
        cutoff = time.time() - retention_days * 86400
        with self._lock:
            self._conn.execute(
                "DELETE FROM send_history WHERE created_at < ?",
                (cutoff,),
            )
            self._conn.execute(
                "DELETE FROM chat_context WHERE timestamp < ?",
                (cutoff,),
            )
            self._conn.commit()
        log.info(f"已清理 {retention_days} 天前的日志")

    def close(self):
        """关闭数据库连接"""
        if self._conn:
            self._conn.close()
            log.info("数据库连接已关闭")


# 全局数据库实例
db = Database()
