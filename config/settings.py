# -*- coding: utf-8 -*-
"""
配置加载模块
从 config.yaml 读取并验证所有配置项
"""

import os
import yaml
from pathlib import Path
from typing import Any, Dict, List, Optional


class Settings:
    """全局配置单例"""

    _instance: Optional["Settings"] = None
    _config: Dict[str, Any] = {}

    def __new__(cls) -> "Settings":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    @classmethod
    def load(cls, config_path: str = "config.yaml") -> "Settings":
        """从 YAML 文件加载配置"""
        path = Path(config_path)
        if not path.exists():
            raise FileNotFoundError(f"配置文件不存在: {config_path}")

        with open(path, "r", encoding="utf-8") as f:
            cls._config = yaml.safe_load(f)

        cls._validate()
        db_path = cls._config.get("database", {}).get("path", "data/agent.db")
        if not os.path.isabs(db_path):
            cls._config["database"]["path"] = str(
                Path(path.parent / db_path).resolve()
            )
        return cls()

    @classmethod
    def _validate(cls) -> None:
        """验证必填配置项"""
        required_top = ["agent", "reply_policy", "llm", "dashboard"]
        for key in required_top:
            if key not in cls._config:
                raise ValueError(f"config.yaml 缺少必填项: {key}")

        valid_policies = ("all_confirm", "all_auto", "selective")
        if cls._config["reply_policy"] not in valid_policies:
            raise ValueError(
                f"reply_policy 必须是 {valid_policies} 之一"
            )

        llm = cls._config.get("llm", {})
        if not llm.get("api_key") or llm["api_key"] == "sk-your-deepseek-api-key-here":
            raise ValueError("请在 config.yaml 中填写有效的 llm.api_key")

    @property
    def agent(self) -> Dict[str, Any]:
        return self._config.get("agent", {})

    @property
    def bridge_mode(self) -> str:
        return self._config.get("bridge_mode", "wm_conhost")

    @property
    def reply_policy(self) -> str:
        return self._config["reply_policy"]

    @property
    def default_action(self) -> str:
        return self._config.get("default_action", "confirm")

    @property
    def contacts(self) -> List[Dict[str, Any]]:
        return self._config.get("contacts", [])

    @property
    def humanizer(self) -> Dict[str, Any]:
        return self._config.get("humanizer", {})

    @property
    def perception(self) -> Dict[str, Any]:
        return self._config.get("perception", {})

    @property
    def mcp(self) -> Dict[str, Any]:
        return self._config.get("mcp", {})

    @property
    def llm(self) -> Dict[str, Any]:
        return self._config.get("llm", {})

    @property
    def context(self) -> Dict[str, Any]:
        return self._config.get("context", {})

    @property
    def safety(self) -> Dict[str, Any]:
        return self._config.get("safety", {})

    @property
    def dashboard(self) -> Dict[str, Any]:
        return self._config.get("dashboard", {})

    @property
    def database(self) -> Dict[str, Any]:
        return self._config.get("database", {})

    @property
    def self_healing(self) -> Dict[str, Any]:
        return self._config.get("self_healing", {})

    @property
    def process_disguise(self) -> Dict[str, Any]:
        return self._config.get("process_disguise", {})

    def get(self, key: str, default: Any = None) -> Any:
        return self._config.get(key, default)

    def __getitem__(self, key: str) -> Any:
        return self._config[key]


settings = Settings()
