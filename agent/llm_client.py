# -*- coding: utf-8 -*-
"""
DeepSeek LLM 客户端 (Task 3.4)
接入 DeepSeek V4 Pro API, 设计严谨的 System Prompt,
确保回复风格拟人且格式纯净。
"""

import random
import threading
import time
from typing import Dict, List, Optional

from utils.logger import log

try:
    from openai import OpenAI
    HAS_OPENAI = True
except ImportError:
    HAS_OPENAI = False


# ---------------------------------------------------------------------------
# System Prompt — 拟人化角色设定
# ---------------------------------------------------------------------------
SYSTEM_PROMPT = """你是微信用户「本人」的AI助手, 正在替本人回复微信消息。

## 你的身份
- 你是一个普通上班族/学生, 年龄25-30岁, 生活在2026年的中国
- 你的回复风格自然、口语化、有人情味, 不当复读机, 不说套话
- 根据对方的语气调整你的语气: 朋友之间可以随意, 长辈/领导则保持尊重

## 回复规则 (严格遵守)
1. **仅输出回复正文** — 不要包含任何说明、注释、前缀、Markdown 格式或代码块
2. **长短适中** — 1-5句话, 像真人微信聊天, 不要写小作文
3. **不编造信息** — 不确定的事情就说不知道, 不要假装知道
4. **敏感话题拒绝** — 涉及转账/密码/验证码/身份证/银行卡时, 回复"这个不太方便在微信上说, 咱们当面聊吧"
5. **保持口语化** — 适当使用"哈哈"、"嗯"、"好的"、"ok"、"懂了"等口语词
6. **基于上下文** — 如果对方提到了之前的话题, 你要接得上

## 示例
- 对方: "周末有空吗?"  →  "周末还没安排呢, 你有什么事吗?"
- 对方: "在吗?"        →  "在的, 怎么啦?"
- 对方: "今天天气真好"   →  "是啊, 难得的好天气, 适合出去走走"
- 对方: "帮我转200块钱"  →  "这个不太方便在微信上说, 咱们当面聊吧"
"""

# 备用 System Prompt (智谱 GLM 等)
SYSTEM_PROMPT_ALT = SYSTEM_PROMPT


class LLMClient:
    """
    DeepSeek LLM 客户端。
    支持主模型 + 备用模型降级, 自动重试, 敏感词过滤。
    """

    def __init__(self, config: Optional[Dict] = None):
        if config is None:
            from config.settings import settings
            config = settings.llm

        self.provider = config.get("provider", "deepseek")
        self.api_base = config.get("api_base", "https://api.deepseek.com/v1")
        self.api_key = config.get("api_key", "")
        self.model = config.get("model", "deepseek-chat")
        self.max_tokens = config.get("max_tokens", 1024)
        self.temperature = config.get("temperature", 0.8)
        self.timeout = config.get("timeout", 30)
        self.max_retries = config.get("max_retries", 2)

        # 备用模型
        fallback = config.get("fallback", {})
        self.fallback_enabled = fallback.get("enabled", False)
        self.fallback_config = fallback

        self._client = None
        self._init_client()

    def _init_client(self):
        """初始化 OpenAI 兼容客户端"""
        if not HAS_OPENAI:
            log.warning("openai 包未安装, LLM 不可用")
            return

        if not self.api_key or self.api_key == "sk-your-deepseek-api-key-here":
            log.warning("未配置有效的 API Key, LLM 功能不可用")
            return

        self._client = OpenAI(
            api_key=self.api_key,
            base_url=self.api_base,
        )

    def generate_reply(
        self,
        message: str,
        contact_name: str,
        context: Optional[List[Dict[str, str]]] = None,
    ) -> Optional[str]:
        """
        生成 AI 回复。

        Args:
            message: 对方发来的最新消息内容
            contact_name: 联系人名称
            context: 最近对话历史 [{role, content}, ...]

        Returns:
            AI 生成的回复文本, 失败返回 None
        """
        if not self._client:
            log.error("LLM 客户端未初始化")
            return None

        # 构建消息列表
        messages = [{"role": "system", "content": SYSTEM_PROMPT}]

        # 加入对话上下文
        if context:
            for item in context[-10:]:  # 最多 10 条历史
                role = item.get("role", "user")
                content = item.get("content", "")
                messages.append({"role": role, "content": content})

        # 当前消息
        messages.append({
            "role": "user",
            "content": f"联系人「{contact_name}」发来消息:\n{message}\n\n请直接输出你的回复:",
        })

        # 调用 LLM (带重试)
        for attempt in range(self.max_retries + 1):
            try:
                response = self._client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    max_tokens=self.max_tokens,
                    temperature=self.temperature,
                    timeout=self.timeout,
                )
                reply = response.choices[0].message.content.strip()

                # 后处理: 清理可能的 markdown 标记
                reply = self._clean_reply(reply)

                if reply:
                    log.info(f"AI 生成回复 ({len(reply)}字符) → {reply[:60]}...")
                    return reply
                else:
                    log.warning("AI 返回空回复")
                    return None

            except Exception as e:
                log.warning(f"LLM 调用失败 (attempt {attempt+1}/{self.max_retries+1}): {e}")
                if attempt < self.max_retries:
                    delay = (attempt + 1) * 2 + random.uniform(0, 1)
                    time.sleep(delay)
                else:
                    # 尝试降级到备用模型
                    return self._fallback_generate(messages)

        return None

    def _fallback_generate(self, messages: List[Dict]) -> Optional[str]:
        """备用模型降级"""
        if not self.fallback_enabled:
            log.error("备用模型未启用, 无法降级")
            return None

        try:
            fb = self.fallback_config
            client = OpenAI(
                api_key=fb.get("api_key", ""),
                base_url=fb.get("api_base", ""),
            )
            # 替换 system prompt
            messages[0]["content"] = SYSTEM_PROMPT_ALT
            response = client.chat.completions.create(
                model=fb.get("model", "glm-4-flash"),
                messages=messages,
                max_tokens=self.max_tokens,
                temperature=self.temperature,
                timeout=self.timeout,
            )
            reply = response.choices[0].message.content.strip()
            reply = self._clean_reply(reply)
            log.info(f"备用模型 ({fb.get('provider')}) 生成回复: {reply[:60]}...")
            return reply
        except Exception as e:
            log.error(f"备用模型也失败: {e}")
            return None

    def _clean_reply(self, text: str) -> str:
        """清理 AI 回复中的格式标记"""
        # 去除 markdown 代码块
        import re
        text = re.sub(r'```[\s\S]*?```', '', text)
        text = text.replace('```', '')
        # 去除首尾空白
        text = text.strip()
        # 去除引号包裹 (某些模型会在回复外加引号)
        if (text.startswith('"') and text.endswith('"')) or \
           (text.startswith("'") and text.endswith("'")):
            text = text[1:-1]
        # 去除常见的 AI 前缀
        prefixes = ["回复:", "回复：", "我的回复:", "AI回复:"]
        for prefix in prefixes:
            if text.startswith(prefix):
                text = text[len(prefix):].strip()
        return text

    def check_safety(self, text: str, blacklist: List[str]) -> bool:
        """
        检查回复内容是否包含敏感词。

        Returns:
            True 如果安全, False 如果命中黑名单
        """
        if not text:
            return True
        for keyword in blacklist:
            if keyword in text:
                log.warning(f"回复命中敏感词黑名单: {keyword}")
                return False
        return True

    @property
    def is_available(self) -> bool:
        return self._client is not None
