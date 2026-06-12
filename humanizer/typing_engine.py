# -*- coding: utf-8 -*-
"""
打字机效应引擎 (Task 3.1)
模拟人类逐字输入行为: 随机间隔, 极低概率打错字并退格。
"""

import random
import time
from typing import List, Optional

from utils.logger import log

# 条件导入
try:
    from pynput.keyboard import Controller as KeyboardController, Key
    HAS_PYNPUT = True
except ImportError:
    HAS_PYNPUT = False

# 中文常用字同音替换 (模拟拼音输入法误触)
_TYPO_MAP = {
    "的": ["得", "地"],
    "了": ["啦"],
    "是": ["事", "时"],
    "我": ["窝"],
    "你": ["拟"],
    "不": ["部"],
    "在": ["再"],
    "他": ["她", "它"],
    "吗": ["嘛"],
    "吧": ["罢"],
    "呢": ["呐"],
}


class TypingEngine:
    """
    打字机效果引擎。
    - 支持配置字符间隔范围
    - 极低概率模拟错字 + 退格修正
    - 支持中文和英文混合输入
    """

    def __init__(
        self,
        interval_range: tuple = (50, 180),
        typo_probability: float = 0.03,
    ):
        self.interval_range = interval_range  # (min_ms, max_ms)
        self.typo_probability = typo_probability
        self._keyboard: Optional[KeyboardController] = None

        if HAS_PYNPUT:
            self._keyboard = KeyboardController()

    def type_text(self, text: str) -> bool:
        """
        逐字输入文本, 模拟打字机效果。

        Args:
            text: 要输入的文本

        Returns:
            是否成功完成输入
        """
        if not self._keyboard:
            log.warning("pynput 不可用, 无法模拟打字")
            return False

        if not text:
            return True

        for i, char in enumerate(text):
            # 随机间隔
            delay_ms = random.randint(*self.interval_range) / 1000.0
            time.sleep(delay_ms)

            # 极低概率打错字
            if random.random() < self.typo_probability:
                self._simulate_typo_and_correct(char)
            else:
                self._type_char(char)

            # 句子结束后稍微停一下
            if char in "。！？；\n.!":
                time.sleep(random.uniform(0.15, 0.4))

        log.debug(f"打字机输入完成: {len(text)} 字符")
        return True

    def _type_char(self, char: str):
        """输入单个字符"""
        try:
            self._keyboard.type(char)
        except Exception:
            pass

    def _simulate_typo_and_correct(self, correct_char: str):
        """模拟打错字并退格修正 (仅对中文生效)"""
        # 查找可能的同音替换
        typo_char = correct_char
        if correct_char in _TYPO_MAP:
            alternatives = _TYPO_MAP[correct_char]
            typo_char = random.choice(alternatives)

        if typo_char != correct_char:
            # 输入错字
            try:
                self._keyboard.type(typo_char)
            except Exception:
                pass
            # 停顿 (模拟意识到打错)
            time.sleep(random.uniform(0.2, 0.5))
            # 按退格键
            try:
                self._keyboard.press(Key.backspace)
                self._keyboard.release(Key.backspace)
            except Exception:
                pass
            time.sleep(random.uniform(0.05, 0.15))

        # 输入正确字符
        try:
            self._keyboard.type(correct_char)
        except Exception:
            pass

    def press_enter(self):
        """按下回车键 (发送消息)"""
        if not self._keyboard:
            return
        try:
            self._keyboard.press(Key.enter)
            self._keyboard.release(Key.enter)
        except Exception as e:
            log.error(f"按回车失败: {e}")


def human_delay(min_sec: float = 2.0, max_sec: float = 8.0) -> float:
    """
    生成符合正态分布的随机思考时间。
    返回值限制在 [min_sec, max_sec] 范围内。
    """
    mean = (min_sec + max_sec) / 2
    std = (max_sec - min_sec) / 4
    delay = random.gauss(mean, std)
    return max(min_sec, min(max_sec, delay))
