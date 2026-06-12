# 微信自动AI回复Agent

基于本地桥接的微信自动AI回复系统，通过纯计算机视觉 (Pure CV) 感知技术监控微信PC客户端 (4.0+)，结合MCP协议调用DeepSeek大语言模型生成回复，结合MCP协议调用DeepSeek大语言模型生成回复，并提供灵活的三模式策略引擎与Web审核面板。



⚠️ **微信版本要求: 4.0+** — 微信3.9.x服务器端已禁止登录，本项目已强制切换为纯视觉 (Pure CV) 感知模式。UIA 模块已禁用。

## 项目结构

```
pj08/
├── main.py                        # 主入口
├── config.yaml                    # 全局配置文件
├── requirements.txt               # Python 依赖清单
├── start_agent.bat                # 一键启动脚本 (Windows)
│
├── config/
│   └── settings.py                # 配置加载与验证
│
├── perception/                    # 多模态感知模块
│   ├── uia_listener.py            # UIA 事件驱动监听器
│   ├── ocr_fallback.py            # OCR 视觉兜底模块
│   └── perception_adapter.py      # 感知适配器 (双通道降级)
│
├── humanizer/                     # 拟人化发送引擎
│   ├── bezier_mouse.py            # 贝塞尔曲线鼠标轨迹
│   ├── typing_engine.py           # 打字机效应模拟
│   └── send_engine.py             # 剪贴板+快捷键发送
│
├── mcp_server/                    # MCP Server
│   ├── tools.py                   # MCP Tool 定义
│   └── wxauto_mcp_server.py      # wxauto-mcp Server 实现
│
├── agent/                         # Agent 核心
│   ├── mcp_host.py                # MCP Host 客户端
│   ├── llm_client.py              # DeepSeek LLM 客户端
│   ├── context_manager.py         # 滑动窗口上下文记忆
│   └── agent_loop.py             # 主消息处理循环
│
├── policy/                        # 策略引擎
│   ├── policy_router.py           # 三模式策略路由
│   ├── state_machine.py           # 消息状态机
│   └── db.py                      # SQLite 数据库
│
├── dashboard/                     # Web Dashboard
│   ├── api.py                     # FastAPI 后端
│   ├── websocket.py               # WebSocket 实时推送
│   └── static/
│       ├── index.html             # Vue3 前端页面
│       ├── app.js                 # Vue3 应用逻辑
│       └── style.css              # 样式表
│
├── monitor/
│   └── health_check.py            # 健康监控与异常自愈
│
└── utils/
    └── logger.py                  # 统一日志模块
```

## 快速开始

### 前置条件

1. **Python 3.10+** 环境
2. **微信 PC 版** (推荐 3.9.x 版本) 已登录
3. **DeepSeek API Key** (在 [DeepSeek 开放平台](https://platform.deepseek.com) 申请)

### 配置

编辑 `config.yaml`，填写必填项：

```yaml
llm:
  api_key: "sk-your-deepseek-api-key-here"   # 改为你的 DeepSeek API Key

reply_policy: "selective"     # all_confirm / all_auto / selective

contacts:                      # selective 模式下的联系人规则
  - remark: "张三"
    match: "张三"
    action: "auto"
    confirm: false
```

### 安装依赖

```bash
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

### 启动

```bash
# 方式一: 一键启动
start_agent.bat

# 方式二: 手动启动
python main.py

# 仅验证配置
python main.py --check-config

# 不启动 Dashboard
python main.py --no-dashboard
```

启动后访问 Dashboard: http://127.0.0.1:8080

## 三种回复模式

| 模式 | 行为 |
|------|------|
| `all_confirm` | 所有消息AI生成回复后需人工确认才发送 |
| `all_auto` | AI全自动生成并发送回复, 无需人工干预 |
| `selective` | 仅对 contacts 列表中的联系人自动处理, 其余走 default_action |

## 核心特性

- **多模态感知**: UIA 事件驱动 (主通道) + OCR 截图兜底 (备用通道)
- **拟人化发送**: 贝塞尔曲线鼠标轨迹 + 剪贴板粘贴 + 随机思考延迟
- **MCP 协议**: 基于 MCP 标准封装的 wxauto-mcp Server
- **安全机制**: 敏感词黑名单 + 触发词拒绝 + 速率限制
- **Web Dashboard**: 实时待确认消息推送, 支持编辑/批准/拒绝/重新生成
- **异常自愈**: 微信窗口检测 + API 降级 + 自动重启

## 安全守则

1. **绝对不注入微信进程** — 全部通过非侵入式外部自动化实现
2. **使用虚拟机测试** — 建议在 VMware/沙盒中运行, 不要用主号
3. **锁定微信版本** — 禁用微信自动更新, 防止控件树变化
4. **启用人工确认** — 生产环境建议使用 `all_confirm` 或 `selective` 模式
5. **定期清理日志** — 配置 `database.log_retention_days` 自动清理

