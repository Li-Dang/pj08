# -*- coding: utf-8 -*-
"""
健康监控与异常自愈模块 (Task 5.2)
检测微信状态、API 连通性, 触发降级与自动恢复。
"""

import threading
import time
from typing import Callable, Dict, Optional

from utils.logger import log


class HealthMonitor:
    """
    健康监控器。
    - 微信窗口存活检测 (防止闪退/掉线)
    - DeepSeek API 连通性检测 (触发降级)
    - 异常计数 → 触发告警/自愈
    """

    def __init__(self):
        from config.settings import settings

        sc = settings.self_healing
        self._watchdog_interval = sc.get("wechat_watchdog_interval", 10)
        self._max_lost_count = sc.get("max_lost_count", 5)
        self._auto_restart = sc.get("auto_restart_wechat", False)
        self._wechat_path = sc.get("wechat_exe_path", "")

        self._running = False
        self._wechat_lost_count = 0
        self._api_fail_count = 0
        self._alerts: list = []  # 告警列表

        # 回调
        self._on_wechat_lost: Optional[Callable] = None
        self._on_api_degraded: Optional[Callable] = None

    def register_wechat_lost_handler(self, handler: Callable):
        self._on_wechat_lost = handler

    def register_api_degraded_handler(self, handler: Callable):
        self._on_api_degraded = handler

    def run(self):
        """启动健康监控循环"""
        self._running = True
        log.info(f"健康监控已启动 (检测间隔: {self._watchdog_interval}s)")

        while self._running:
            try:
                self._check_wechat()
                self._check_api()
                self._check_rate()
            except Exception as e:
                log.error(f"健康监控异常: {e}")

            time.sleep(self._watchdog_interval)

    def stop(self):
        self._running = False

    # ================================================================
    # 微信窗口检测
    # ================================================================

    def _check_wechat(self):
        """检测微信窗口是否存活"""
        online = self._is_wechat_running()

        if online:
            if self._wechat_lost_count > 0:
                log.info(f"微信窗口已恢复 (之前丢失 {self._wechat_lost_count} 次)")
                self._wechat_lost_count = 0
        else:
            self._wechat_lost_count += 1
            log.warning(
                f"微信窗口丢失! ({self._wechat_lost_count}/{self._max_lost_count})"
            )

            if self._wechat_lost_count >= self._max_lost_count:
                self._handle_wechat_lost()

    def _is_wechat_running(self) -> bool:
        """检查微信是否在运行 (WeChat 4.0+ 兼容)"""
        # 方法 1: 进程检测 (优先)
        try:
            import psutil
            for proc in psutil.process_iter(["name"]):
                if "wechat" in proc.info["name"].lower():
                    return True
        except Exception:
            pass

        # 方法 2: win32gui 按标题模糊匹配 (4.0+ 兼容)
        try:
            import win32gui

            def _enum_visible(hwnd, results):
                if not win32gui.IsWindowVisible(hwnd):
                    return True
                title = win32gui.GetWindowText(hwnd)
                for kw in ["微信", "WeChat"]:
                    if kw in title:
                        results.append(hwnd)
                        return False
                return True

            results = []
            win32gui.EnumWindows(_enum_visible, results)
            if results:
                return True
        except Exception:
            pass

        # 方法 3: ctypes 兜底
        try:
            import ctypes
            user32 = ctypes.windll.user32
            for name in ["微信", "WeChat"]:
                hwnd = user32.FindWindowW(None, name)
                if hwnd:
                    return True
        except Exception:
            pass

        return False
    def _handle_wechat_lost(self):
        """微信丢失处理: 自动重启或告警"""
        log.error("微信客户端连续丢失, 触发异常处理")

        alert = {
            "type": "wechat_lost",
            "timestamp": time.time(),
            "message": "微信客户端丢失, 请检查",
        }
        self._alerts.append(alert)

        # 回调通知 (暂停 Agent)
        if self._on_wechat_lost:
            self._on_wechat_lost()

        # 自动重启
        if self._auto_restart and self._wechat_path:
            self._restart_wechat()

    def _restart_wechat(self):
        """重启微信客户端"""
        import subprocess
        try:
            log.info(f"正在重启微信: {self._wechat_path}")
            subprocess.Popen(
                [self._wechat_path],
                shell=True,
            )
            # 重置计数, 等待微信启动
            self._wechat_lost_count = 0
            time.sleep(15)
        except Exception as e:
            log.error(f"微信重启失败: {e}")

    # ================================================================
    # API 连通性检测
    # ================================================================

    def _check_api(self):
        """检测 DeepSeek API 连通性"""
        from config.settings import settings
        llm_cfg = settings.llm
        api_key = llm_cfg.get("api_key", "")

        if not api_key or api_key == "sk-your-deepseek-api-key-here":
            return  # 未配置, 跳过

        try:
            import requests
            resp = requests.get(
                f"{llm_cfg.get('api_base', '')}/models",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=10,
            )
            if resp.status_code == 200:
                if self._api_fail_count > 0:
                    log.info("API 连通性已恢复")
                    self._api_fail_count = 0
            else:
                self._api_fail_count += 1
                log.warning(f"API 响应异常: HTTP {resp.status_code}")
        except Exception as e:
            self._api_fail_count += 1
            log.warning(f"API 连通性检测失败 ({self._api_fail_count}): {e}")

        if self._api_fail_count >= 3:
            self._handle_api_degraded()

    def _handle_api_degraded(self):
        """API 降级处理: 强制转为人工确认模式"""
        log.error("DeepSeek API 连续不可用, 触发降级")
        alert = {
            "type": "api_degraded",
            "timestamp": time.time(),
            "message": "LLM API 不可用, 消息已转为人确认",
        }
        self._alerts.append(alert)

        if self._on_api_degraded:
            self._on_api_degraded()

    # ================================================================
    # 速率监控
    # ================================================================

    def _check_rate(self):
        """检查内存/CPU使用率 (防内存泄漏)"""
        try:
            import psutil
            proc = psutil.Process()
            mem_mb = proc.memory_info().rss / 1024 / 1024

            if mem_mb > 500:  # 超过 500MB 告警
                log.warning(f"进程内存使用偏高: {mem_mb:.0f} MB")
        except Exception:
            pass

    # ================================================================
    # 对外接口
    # ================================================================

    def get_alerts(self) -> list:
        """获取最近的告警列表"""
        alerts = self._alerts[:]
        self._alerts.clear()
        return alerts

    def get_status(self) -> Dict:
        """获取总体健康状态"""
        return {
            "wechat_online": self._is_wechat_running(),
            "wechat_lost_count": self._wechat_lost_count,
            "api_fail_count": self._api_fail_count,
            "alerts": self.get_alerts(),
        }

    @property
    def is_healthy(self) -> bool:
        return self._wechat_lost_count < self._max_lost_count

