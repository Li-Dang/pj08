import sys; sys.path.insert(0,'.')
from config.settings import Settings; Settings.load('config.yaml')
from agent.llm_client import LLMClient
llm = LLMClient()
print(f"is_available: {llm.is_available}")
r = llm.generate_reply("\u4f60\u597d", "Test")
print(f"LLM reply: {r[:50] if r else \"FAILED\"}")
