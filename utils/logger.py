# -*- coding: utf-8 -*-
"""
统一日志模块
同时输出到控制台和文件, 支持按天轮转
"""

import logging
import sys
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path


def setup_logger(
    name: str = "wxagent",
    log_dir: str = "data",
    level: int = logging.INFO,
) -> logging.Logger:
    """配置并返回全局 logger"""

    Path(log_dir).mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger(name)
    logger.setLevel(level)

    # 避免重复添加 handler
    if logger.handlers:
        return logger

    fmt = logging.Formatter(
        "[%(asctime)s] %(levelname)-7s %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # 控制台 (强制 UTF-8, 避免 emoji 在 GBK 终端乱码)
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(level)
    console.setFormatter(fmt)
    # 确保 stdout 使用 utf-8
    if hasattr(console.stream, 'reconfigure'):
        console.stream.reconfigure(encoding='utf-8', errors='replace')
    logger.addHandler(console)

    # 文件 (按天轮转, 保留 30 天)
    file_handler = TimedRotatingFileHandler(
        filename=Path(log_dir) / "agent.log",
        when="midnight",
        interval=1,
        backupCount=30,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)

    return logger


# 默认 logger 实例
log = setup_logger()
