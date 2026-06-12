import sys, time, os
sys.path.insert(0, '.')
os.chdir('C:/Users/Li/Desktop/pj08')

from config.settings import Settings; Settings.load('config.yaml')
from perception.cv_perception import CVPerception
from perception.perception_adapter import PerceptionAdapter

print("=== 1. CV Perception ===")
cv = CVPerception(window_names=['\u5fae\u4fe1','WeChat'])
cv.start()
time.sleep(3)

pv = cv.find_wechat_window()
print(f"Window: {pv}")

if pv and pv[0] > 0:
    print("Collecting 3 rounds of CV poll...")
    for i in range(3):
        msgs = cv.get_new_messages()
        print(f"  Round {i}: {len(msgs)} new msgs")
        for m in msgs[:3]:
            print(f"    [{m['source']}] {m['content'][:50]}")
        time.sleep(1)

    print()
    print("=== 2. Full Pipeline ===")
    adapter = PerceptionAdapter()
    
    from agent.agent_loop import AgentLoop
    from agent.llm_client import LLMClient
    from agent.context_manager import ContextManager
    from policy.policy_router import PolicyRouter
    from policy.state_machine import StateMachine
    
    llm = LLMClient()
    print(f"LLM available: {llm.is_available}")
    
    ctx = ContextManager()
    pr = PolicyRouter()
    sm = StateMachine()
    
    # Test with a sample message
    test_msg = {"contact_name":"Test","content":"\u4f60\u597d","is_group":False,"source":"cv"}
    reply = llm.generate_reply("\u4f60\u597d", "Test")
    print(f"LLM reply: {reply[:50] if reply else 'NONE'}")
    
    # Try create_pending
    try:
        sid = sm.create_pending("Test", "\u4f60\u597d", reply or "no reply")
        print(f"create_pending OK: {sid}")
    except Exception as e:
        print(f"create_pending FAIL: {e}")
else:
    print("WeChat window NOT FOUND or minimized!")
