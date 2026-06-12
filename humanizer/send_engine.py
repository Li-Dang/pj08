# -*- coding: utf-8 -*-
"""
拟人化发送引擎 (Task 3.1)
整合贝塞尔鼠标 + 打字机效果 + 剪贴板快捷键, 实现拟人化消息发送。
"""

import random
import time
from typing import Optional

from utils.logger import log

from .bezier_mouse import bezier_move, click_at
from .typing_engine import TypingEngine, human_delay

try:
    import pyperclip
    HAS_CLIPBOARD = True
except ImportError:
    HAS_CLIPBOARD = False

try:
    from pynput.keyboard import Controller as KeyboardController, Key
    HAS_PYNPUT = True
except ImportError:
    HAS_PYNPUT = False


class SendEngine:
    """
    拟人化发送引擎。
    策略: 剪贴板 Ctrl+V 粘贴 + Enter 发送 (推荐, 免逐字输入)
         或打字机效果逐字输入 + Enter 发送
    """

    def __init__(
        self,
        use_bezier: bool = True,
        mouse_speed: float = 1.0,
        use_typing: bool = False,
        typing_interval: tuple = (50, 180),
        typo_prob: float = 0.03,
        think_delay: tuple = (2.0, 8.0),
        pre_send_jitter: tuple = (0.3, 1.5),
    ):
        self.use_bezier = use_bezier
        self.mouse_speed = mouse_speed
        self.use_typing = use_typing
        self.think_delay = think_delay
        self.pre_send_jitter = pre_send_jitter

        self._typing_engine = TypingEngine(
            interval_range=typing_interval,
            typo_probability=typo_prob,
        )

    def send_message(
        self,
        text: str,
        input_box_position: Optional[tuple] = None,
        send_button_position: Optional[tuple] = None,
    ) -> bool:
        """
        发送一条消息到微信聊天窗口。

        Args:
            text: 要发送的消息文本
            input_box_position: 输入框屏幕坐标 (x, y), None 则假设焦点已在输入框
            send_button_position: 发送按钮坐标, None 则用 Enter 键发送

        Returns:
            是否发送成功
        """
        if not text:
            log.warning("空消息, 跳过发送")
            return False

        # 1. 模拟人类思考延迟
        think_sec = human_delay(*self.think_delay)
        log.debug(f"模拟思考延迟: {think_sec:.1f}s")
        time.sleep(think_sec)

        # 2. 点击输入框 (如果提供了坐标)
        if input_box_position:
            self._click_input_box(*input_box_position)

        # 3. 发送前微调延迟
        jitter = random.uniform(*self.pre_send_jitter)
        time.sleep(jitter)

        # 4. 输入文本
        if self.use_typing:
            # 打字机逐字输入
            self._typing_engine.type_text(text)
        else:
            # 剪贴板粘贴 (推荐)
            if not self._paste_text(text):
                return False

        # 5. 发送
        if send_button_position:
            self._click_send_button(*send_button_position)
        else:
            self._press_enter()

        log.info(f"消息已发送 ({len(text)} 字符)")
        return True

    def _click_input_box(self, x: int, y: int):
        """移动鼠标到输入框并点击"""
        if self.use_bezier:
            bezier_move(x, y, duration=random.uniform(0.3, 0.6), speed_factor=self.mouse_speed)
        else:
            from .bezier_mouse import linear_move
            linear_move(x, y)
        time.sleep(random.uniform(0.05, 0.12))
        click_at(x, y)

    def _click_send_button(self, x: int, y: int):
        """点击发送按钮"""
        if self.use_bezier:
            bezier_move(x, y, duration=random.uniform(0.2, 0.4), speed_factor=self.mouse_speed)
        else:
            from .bezier_mouse import linear_move
            linear_move(x, y)
        time.sleep(random.uniform(0.03, 0.08))
        click_at(x, y)

    def _press_enter(self):
        """按 Enter 发送"""
        if not HAS_PYNPUT:
            return
        try:
            kb = KeyboardController()
            time.sleep(random.uniform(0.03, 0.08))
            kb.press(Key.enter)
            kb.release(Key.enter)
        except Exception as e:
            log.error(f"按 Enter 失败: {e}")

    def _paste_text(self, text: str) -> bool:
        """
        将文本写入剪贴板并通过 Ctrl+V 粘贴。

        Returns:
            是否粘贴成功
        """
        if not HAS_CLIPBOARD:
            log.error("pyperclip 未安装, 无法使用剪贴板")
            return False

        if not HAS_PYNPUT:
            log.error("pynput 未安装, 无法模拟 Ctr+V")
            return False

        try:
            # 写入剪贴板
            pyperclip.copy(text)

            # 验证剪贴板
            time.sleep(0.05)
            clip_text = pyperclip.paste()
            if clip_text != text:
                log.warning(f"剪贴板验证失败, 重试...")
                pyperclip.copy(text)
                time.sleep(0.1)

            # 模拟 Ctrl+V
            kb = KeyboardController()
            time.sleep(random.uniform(0.05, 0.15))
            with kb.pressed(Key.ctrl):
                kb.press('v')
                kb.release('v')
            time.sleep(random.uniform(0.08, 0.2))

            return True
        except Exception as e:
            log.error(f"剪贴板粘贴失败: {e}")
            return False


# 便捷工厂函数
def create_send_engine(cfg: dict) -> SendEngine:
    """从 config 创建 SendEngine 实例"""
    return SendEngine(
        use_bezier=cfg.get("bezier_mouse", True),
        mouse_speed=cfg.get("mouse_speed", 1.0),
        use_typing=cfg.get("typing_effect", False),
        typing_interval=tuple(cfg.get("typing_interval", [50, 180])),
        typo_prob=cfg.get("typo_probability", 0.03),
        think_delay=tuple(cfg.get("think_delay", [2.0, 8.0])),
        pre_send_jitter=tuple(cfg.get("pre_send_jitter", [0.3, 1.5])),
    )
