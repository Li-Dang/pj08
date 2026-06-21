# -*- coding: utf-8 -*-
"""
策略路由器 (Task 4.1)
解析 config.yaml, 实现三种回复模式的精准路由:
  - all_confirm: 所有消息需人工确认
  - all_auto:    所有消息全自动回复
  - selective:   指定联系人自动/确认/忽略
"""

import re
from typing import Any, Dict, List, Optional, Tuple

from utils.logger import log


class PolicyRouter:
    """
    三模式策略路由器。
    根据回复策略和联系人规则, 决定每条消息的处理动作。
    """

    # 有效动作
    ACTION_AUTO = "auto"        # 全自动回复
    ACTION_CONFIRM = "confirm"   # 需要人工确认
    ACTION_IGNORE = "ignore"    # 忽略

    def __init__(self):
        from config.settings import settings

        self._policy = settings.reply_policy
        self._default_action = settings.default_action
        self._contacts: List[Dict[str, Any]] = settings.contacts

        # 预编译正则规则
        self._compiled_rules: List[Dict[str, Any]] = []
        for c in self._contacts:
            raw_match = c.get("match", "")
            # 支持 match 为字符串或字符串列表 (多个备选写法, 应对 OCR 误差)
            if isinstance(raw_match, list):
                alternatives = [m.strip() for m in raw_match if m.strip()]
                primary = alternatives[0] if alternatives else ""
            else:
                primary = str(raw_match).strip()
                alternatives = [primary] if primary else []

            rule = {
                "match": primary,
                "alternatives": alternatives,
                "action": c.get("action", "auto"),
                "confirm": c.get("confirm", False),
                "notes": c.get("notes", ""),
                "is_regex": self._is_regex_pattern(primary),
            }
            if rule["is_regex"]:
                try:
                    rule["compiled"] = re.compile(primary)
                except re.error:
                    log.warning(f"无效正则: {primary}")
                    rule["compiled"] = None
            self._compiled_rules.append(rule)

    def route(
        self,
        contact_name: str,
        is_group: bool = False,
    ) -> Tuple[str, bool]:
        """
        对一条消息进行策略路由。

        Args:
            contact_name: 联系人名称/备注
            is_group: 是否为群聊

        Returns:
            (action, needs_confirm):
                action: "auto" / "confirm" / "ignore"
                needs_confirm: True 表示需要人工确认
        """
        # 模式一: all_confirm
        if self._policy == "all_confirm":
            return (self.ACTION_CONFIRM, True)

        # 模式二: all_auto
        if self._policy == "all_auto":
            return (self.ACTION_AUTO, False)

        # 模式三: selective
        if self._policy == "selective":
            return self._selective_route(contact_name)

        # 未知策略, 走安全默认
        log.warning(f"未知回复策略: {self._policy}, 使用 confirm 兜底")
        return (self.ACTION_CONFIRM, True)

    def _selective_route(self, contact_name: str) -> Tuple[str, bool]:
        """
        选择性路由: 匹配联系人规则, 未命中走默认动作。
        """
        # 遍历规则列表, 按顺序匹配 (第一条命中即返回)
        for rule in self._compiled_rules:
            if self._match_contact(contact_name, rule):
                action = rule["action"]
                needs_confirm = rule.get("confirm", False)
                log.debug(
                    f"选择性路由命中: {contact_name} → {action}"
                    f" (确认={needs_confirm}, 规则={rule['notes']})"
                )
                return (action, needs_confirm)

        # 未命中规则: 使用 default_action
        default = self._default_action
        if default == "auto":
            return (self.ACTION_AUTO, False)
        elif default == "ignore":
            return (self.ACTION_IGNORE, False)
        else:
            return (self.ACTION_CONFIRM, True)

    def _match_contact(self, contact_name: str, rule: Dict[str, Any]) -> bool:
        """
        检查联系人是否匹配某条规则。
        支持精确匹配、正则匹配、子串匹配、多备选、模糊匹配。
        """
        # 正则匹配
        if rule["is_regex"] and rule.get("compiled"):
            return bool(rule["compiled"].search(contact_name))

        # 遍历所有备选写法 (精确/子串匹配)
        for alt in rule.get("alternatives", [rule["match"]]):
            if not alt:
                continue
            if alt in contact_name:
                return True

        # 模糊匹配: 长度相同且仅差 1 个字符 (OCR 形近字容错)
        for alt in rule.get("alternatives", [rule["match"]]):
            if not alt or len(alt) != len(contact_name):
                continue
            diffs = sum(1 for a, b in zip(alt, contact_name) if a != b)
            if diffs == 1:
                log.info(f"模糊匹配命中: OCR='{contact_name}' ≈ 规则='{alt}'")
                return True

        return False

    @staticmethod
    def _is_regex_pattern(pattern: str) -> bool:
        """
        判断字符串是否为正则表达式。
        启发式: 包含 .* + ? [] {} ^ $ | 等正则元字符。
        """
        regex_chars = set(".*+?[]{}^$|\\()")
        return any(c in pattern for c in regex_chars)

    def add_contact_rule(
        self,
        match: str,
        action: str = "auto",
        confirm: bool = False,
        notes: str = "",
    ):
        """动态添加联系人规则 (运行时)"""
        rule = {
            "match": match,
            "action": action,
            "confirm": confirm,
            "notes": notes,
            "is_regex": self._is_regex_pattern(match),
        }
        if rule["is_regex"]:
            rule["compiled"] = re.compile(match)
        self._compiled_rules.append(rule)
        log.info(f"动态添加规则: {match} → {action}")

    def remove_contact_rule(self, match: str):
        """动态移除联系人规则"""
        before = len(self._compiled_rules)
        self._compiled_rules = [
            r for r in self._compiled_rules if r["match"] != match
        ]
        if len(self._compiled_rules) < before:
            log.info(f"移除规则: {match}")

    def get_rules(self) -> List[Dict[str, Any]]:
        """返回当前所有规则"""
        return [
            {
                "match": r["match"],
                "action": r["action"],
                "confirm": r.get("confirm", False),
                "notes": r.get("notes", ""),
            }
            for r in self._compiled_rules
        ]

    @property
    def policy_mode(self) -> str:
        return self._policy
