# WeChat Auto AI Reply Agent — 项目总览与技术文档

## 1. 项目概述

基于纯计算机视觉 (Pure CV) 的微信自动 AI 回复系统。通过周期性截图 + 图像差量检测 + OCR 识别微信 PC 客户端 (4.0+) 的新消息，调用 DeepSeek 大语言模型生成回复，经由 Web Dashboard 人工审核后拟人化发送。

**运行环境**: Windows 10/11, Python 3.10+, 微信 PC 版 4.0+

---

## 2. 技术架构

```
[微信PC 4.0+ 窗口]
    ↓ 截图 (Pillow ImageGrab)
[CV 感知层 — cv_perception.py]
    ├── 窗口定位: Qt class name + 标题匹配
    ├── 差量检测: dHash 感知哈希比对 (16x16, 阈值 0.02)
    └── OCR 识别: RapidOCR (ONNX Runtime)
    ↓ 消息队列
[Agent 核心 — agent_loop.py]
    ├── 策略路由: all_confirm / all_auto / selective
    ├── 上下文记忆: 滑动窗口 (每联系人最近 8 轮)
    └── LLM 调用: DeepSeek (OpenAI-compatible API)
    ↓
[Dashboard — FastAPI + Vue3]
    ├── 待确认消息列表 (WebSocket 实时推送)
    └── 操作: 发送 / 编辑 / 拒绝 / 重新生成
    ↓
[拟人化发送 — humanizer/send_engine.py]
    ├── 贝塞尔曲线鼠标轨迹
    ├── 剪贴板 + Ctrl+V 粘贴
    └── 随机思考延迟 (2-8秒)
```

### 关键设计决策

| 决策 | 选择 | 为什么 |
|------|------|--------|
| 感知方式 | 纯 CV (截图 + OCR) | 微信 4.0+ 用自绘 UI (DirectUI/Qt)，UIA 全面失效 |
| OCR 引擎 | RapidOCR | PaddleOCR 3.x 在 Windows 上有 OneDNN PIR bug |
| 窗口检测 | Qt class name 优先 | 微信 4.0+ 窗口标题随联系人动态变化 |
| 变化检测 | dHash 感知哈希 | 极轻量 (17x16 像素灰度比较)，CPU 占用低 |
| 发送方式 | 剪贴板 + pynput 模拟按键 | 避免直接写入控件属性（反作弊检测）|

---

## 3. 核心模块

### 3.1 CV 感知 (perception/)

**cv_perception.py** — 纯视觉感知核心
- `find_wechat_window()`: 按 Qt class name (`Qt51514QWindowIcon`) 定位窗口，排除最小化/负坐标
- `compute_frame_hash()`: dHash 算法，缩放为 17x16 灰度图，逐行比较相邻像素
- `has_frame_changed()`: 汉明距离 / 256 > 阈值 (0.02) → 画面变化
- `capture_chat_area()`: 截图 + 按 `chat_crop` 比例裁剪，**检查微信是否在前台**
- `get_new_messages()`: 截图 → 差量检测 → OCR → 消重 → 返回新消息列表

**perception_adapter.py** — 适配层
- 管理 CV 轮询线程 (0.5s 间隔) + 消息分发线程
- 提供 `get_new_messages()` 统一接口给 Agent 调用
- 消息消重窗口: 5 秒 (config `dedup_window`)

**uia_listener.py** — 已废弃
- WeChat 3.9.x 时代的 UIA 事件监听，4.0+ 中永久禁用
- `_is_uia_viable()` 检测到 `pure_cv` 模式时静默跳过

**wxauto_bridge.py** — 半废弃
- wxauto 库的桥接层，4.0+ 中大部分方法不可用
- `initialize()` 在 `pure_cv` 模式下拒绝初始化

### 3.2 OCR 引擎选型历程

| 方案 | 状态 | 原因 |
|------|------|------|
| PaddleOCR 3.6.0 + PaddlePaddle 3.3.1 | ❌ 废弃 | `ConvertPirAttribute2RuntimeAttribute` OneDNN bug，环境变量 `FLAGS_use_onednn=0` 在 3.x 中不生效 |
| WeChatOCR.exe | ❌ 未找到 | 微信 4.0+ 安装目录中未发现 OCR 可执行文件 |
| EasyOCR | ⏸️ 备选 | 功能可用，但依赖 PyTorch (~2GB)，安装成本高 |
| **RapidOCR** | ✅ 当前使用 | 与 PaddleOCR 同模型，转为 ONNX 格式，无需 PaddlePaddle |

当前 `_init_ocr()` 实现: RapidOCR 优先 → 失败则降级 WeChatOCR。

### 3.3 Agent 核心 (agent/)

**agent_loop.py** — 主消息处理循环
- `run()` → `_tick()` → `get_new_messages()` → `_process_message()`
- 处理流水线: 安全过滤 → 消重 → 上下文添加 → 策略路由 → LLM 生成 → 存储/发送
- 速率限制: 每分钟最多 20 条 (config `rate_limit_per_minute`)

**llm_client.py** — DeepSeek LLM 客户端
- OpenAI-compatible API 调用
- System Prompt: 拟人化角色设定 (25-30岁上班族)
- 敏感词黑名单: 转账/密码/验证码/身份证/银行卡

**context_manager.py** — 滑动窗口上下文
- 每个联系人保留最近 8 轮对话 (config `max_turns`)
- Token 上限 4096 (config `max_tokens`)

### 3.4 策略引擎 (policy/)

**policy_router.py** — 三模式路由
- `all_confirm`: 全部需人工确认
- `all_auto`: 全自动发送
- `selective`: 按联系人规则匹配，未命中走 `default_action`
- 匹配支持精确、子串、正则

**state_machine.py** — 消息状态机
- Pending → Approved/Edited/Rejected → Sent/Failed
- 启动时自动 `db.initialize()`

**db.py** — SQLite 持久化
- `pending_messages`: 待确认消息
- `send_history`: 发送历史
- `chat_context`: 对话上下文 (可选)

### 3.5 Dashboard (dashboard/)

- 后端: FastAPI + WebSocket
- 前端: Vue3 单页应用 (static/index.html + app.js + style.css)
- API: `/api/pending`, `/api/action`, `/api/policy`, WebSocket `/ws`

### 3.6 拟人化发送 (humanizer/)

**send_engine.py** — 发送引擎
- 剪贴板粘贴: `pyperclip.copy()` + `pynput` Ctrl+V
- 贝塞尔鼠标: `bezier_mouse.py` 平滑轨迹
- 打字机效果: `typing_engine.py` (可选，当前默认关闭)
- 随机延迟: 思考 2-8s + 发送前抖动 0.3-1.5s

---

## 4. 配置文件 (config.yaml)

### 关键参数

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `perception.mode` | `pure_cv` | 感知模式 (`pure_cv` / `hybrid`) |
| `perception.cv_poll_interval` | `0.5` | CV 轮询间隔 (秒) |
| `perception.cv_diff_threshold` | `0.02` | dHash 变化阈值 (0-1) |
| `perception.chat_crop` | `[0.0, 0.08, 0.0, 0.12]` | 截图裁剪 [左%, 上%, 右%, 下%] |
| `perception.wechat_window_names` | `["微信","WeChat"]` | 窗口标题关键词 (类名匹配优先) |
| `reply_policy` | `selective` | `all_confirm` / `all_auto` / `selective` |
| `llm.api_key` | 必填 | DeepSeek API Key |
| `llm.model` | `deepseek-chat` | 模型名称 |

---

## 5. 已修复的 Bug 清单

此版本相比原始代码修复了以下关键问题:

| # | 问题 | 影响 | 修复位置 |
|---|------|------|---------|
| 1 | `agent_loop.set_perception()` 从未调用 | Agent 收不到任何消息 | `main.py:228` |
| 2 | `db.initialize()` 从未调用 | 消息无法存入 SQLite | `policy/state_machine.py:42` |
| 3 | 微信最小化时窗口坐标为负值 | 截图无效 (截到 10x10 垃圾像素) | `cv_perception.py:find_wechat_window()` |
| 4 | 微信 4.0+ 窗口标题动态变化 | 按 "微信" 标题搜不到窗口 | `cv_perception.py:find_wechat_window()` — 加入 Qt class name 匹配 |
| 5 | 早期 `return loop` 插在 `thread.start()` 之前 | Agent 线程从未启动 | `main.py:112` (已删除) |
| 6 | OCR 异步初始化 vs CV 轮询竞态 | 首次变化检测被消耗，OCR 永不运行 | `cv_perception.py:get_new_messages()` — 重置 `_last_frame_hash` |
| 7 | 非前台窗口截图到其他应用内容 | 大量误报消息 (从 Codex/浏览器识别) | `cv_perception.py:capture_chat_area()` — 前台窗口检查 |
| 8 | PaddleOCR+PaddlePaddle 3.3.1 OneDNN bug | OCR 推理崩溃 | 替换为 RapidOCR |
| 9 | MCP Server 在 Python 3.13+anyio 4.x 下崩溃 | 主进程被杀 | `main.py:start_mcp_server()` — 暂时禁用 |

---

## 6. 启动与测试

```bash
# 安装依赖
pip install -r requirements.txt  # 如果 RapidOCR 不在 requirements.txt，额外: pip install rapidocr-onnxruntime

# 验证配置
python main.py --check-config

# 启动 (Dashboard 在 http://127.0.0.1:8080)
python main.py
```

**测试流程**:
1. 微信 4.0+ 登录，打开某个聊天窗口
2. 微信窗口必须在最前台 (不能被其他窗口遮挡)
3. `python main.py` 启动 Agent
4. 等 20 秒 (RapidOCR 初始化 3秒 + CV 首次扫描 ~7秒)
5. 用另一台设备向该聊天发送消息
6. 刷新 http://127.0.0.1:8080 查看待确认消息
7. 点击 "发送" 或 "编辑后发送"

**日志位置**: `data/agent.log` (按天轮转，保留 30 天)

---

## 7. 常见问题与调试

### Dashboard 一片空白
1. 检查 `data/agent.log` 是否有 `Agent 消息处理循环已启动` 和 `CV 轮询: 检测到 N 条新消息`
2. 确认微信窗口未最小化且在**前台**
3. 确认 `config.yaml` 中 `llm.api_key` 有效
4. 确认 RapidOCR 已安装: `pip list | findstr rapidocr`

### 大量误报消息
- 原因: 微信窗口被其他应用遮挡，截图为其他应用内容
- 解决: 确保微信在前台，或增大 `cv_diff_threshold` 降低灵敏度

### OCR 识别效果差
- RapidOCR 使用 PP-OCRv5 模型，中文识别精度与 PaddleOCR 一致
- 可调整 `chat_crop` 参数精确裁剪聊天区域

---

## 8. 依赖清单

```
# 核心
fastapi>=0.100.0
uvicorn>=0.23.0
pyyaml>=6.0
openai>=1.0.0          # DeepSeek API (兼容 OpenAI SDK)
aiohttp>=3.8.0

# CV 感知
Pillow>=10.0.0
opencv-python>=4.5.0
numpy>=1.24.0
rapidocr-onnxruntime   # OCR 引擎 (替代 PaddleOCR)

# Windows 自动化
pywin32>=306           # win32gui/win32con 窗口操作
pynput>=1.7.0          # 键盘鼠标模拟
pyperclip>=1.8.0       # 剪贴板操作
pyautogui>=0.9.0       # 可选: 屏幕操作备用

# 以下已被替代或禁用:
# paddleocr              → 替换为 rapidocr-onnxruntime
# paddlepaddle           → 不再需要
# wxauto                 → WeChat 4.0+ 不可用
# mcp (>=1.0.0)          → 暂时禁用 (Python 3.13 anyio 兼容性)
```

---

## 9. 待改进项

1. **MCP Server 重新启用**: 等 anyio 修复 Python 3.13 兼容性后恢复
2. **发送人识别**: 当前所有 OCR 消息 `contact_name` 均为 "CV-Detected"，未实现发送者区分
3. **OCR 噪音过滤**: 可增加文本长度/语义过滤，减少侧边栏 UI 文字的误识别
4. **多联系人并发**: 当前截图覆盖整个窗口，未区分不同联系人的消息
5. **PaddleOCR 恢复**: 等 PaddlePaddle 修复 OneDNN PIR bug 后可恢复作为备选引擎

---

## 10. 文件结构

```
pj08/
├── main.py                       # 主入口 (启动顺序: Dashboard → Perception → Agent → Monitor)
├── config.yaml                   # 全局配置
├── requirements.txt              # Python 依赖
├── start_agent.bat               # Windows 一键启动脚本
│
├── config/settings.py            # 配置加载与验证
│
├── perception/
│   ├── cv_perception.py          # 纯 CV 感知核心 (RapidOCR + dHash 差量检测)
│   ├── perception_adapter.py     # 适配层 (CV 轮询 + 消息分发)
│   ├── ocr_fallback.py           # 兼容 shim (重导出 cv_perception.CVPerception)
│   ├── uia_listener.py           # 已废弃: UIA 事件监听 (WeChat 3.9.x 专用)
│   └── wxauto_bridge.py          # 半废弃: wxauto 桥接 (WeChat 3.9.x 专用)
│
├── humanizer/
│   ├── send_engine.py            # 剪贴板 + Ctrl+V 拟人化发送
│   ├── bezier_mouse.py           # 贝塞尔曲线鼠标轨迹
│   └── typing_engine.py          # 打字机效果 (可选)
│
├── agent/
│   ├── agent_loop.py             # 主消息处理循环
│   ├── llm_client.py             # DeepSeek LLM 客户端
│   ├── context_manager.py        # 滑动窗口上下文记忆
│   └── mcp_host.py               # MCP Host (MCP Server 禁用后暂不活跃)
│
├── policy/
│   ├── policy_router.py          # 三模式策略路由
│   ├── state_machine.py          # 消息状态机
│   └── db.py                     # SQLite 数据库
│
├── dashboard/
│   ├── api.py                    # FastAPI 后端
│   ├── websocket.py              # WebSocket 实时推送
│   └── static/                   # Vue3 前端
│       ├── index.html
│       ├── app.js
│       └── style.css
│
├── mcp_server/                   # MCP Server (暂时禁用)
├── monitor/health_check.py       # 健康监控与异常自愈
└── utils/logger.py               # 统一日志 (控制台 + 文件按天轮转)
```
