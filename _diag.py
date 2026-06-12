import sqlite3, sys, time, os
sys.path.insert(0, '.')
os.chdir('C:/Users/Li/Desktop/pj08')

# Check database
conn = sqlite3.connect('data/agent.db')
conn.row_factory = sqlite3.Row
r = conn.execute('SELECT count(*) as c FROM pending_messages').fetchone()
print(f'DB Pending: {r["c"]}')
conn.close()

# Simulate full pipeline
from config.settings import Settings; Settings.load('config.yaml')

# CV perception
from perception.cv_perception import CVPerception
cv = CVPerception(window_names=['\u5fae\u4fe1','WeChat'])
pv = cv.find_wechat_window()
print(f'WeChat window: {pv}')
if pv:
    img = cv.capture_chat_area()
    print(f'Screenshot: {img.size}')
    texts = cv._run_ocr(img)
    print(f'OCR: {len(texts)} texts')
    for t in texts[:5]:
        print(f'  - {t[:60]}')

# Agent side - simulate message processing
from agent.agent_loop import AgentLoop
from agent.llm_client import LLMClient
from agent.context_manager import ContextManager
from policy.policy_router import PolicyRouter
from policy.state_machine import StateMachine
from policy.db import db

db.initialize()
sm = StateMachine()
pr = PolicyRouter()
llm = LLMClient()
ctx = ContextManager()

print(f'Policy mode: {pr.policy_mode}')
action, confirm = pr.route('CV-Detected', False)
print(f'Route CV-Detected: action={action}, confirm={confirm}')
