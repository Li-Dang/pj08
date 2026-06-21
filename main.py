# -*- coding: utf-8 -*-
"""
WeChat Auto AI Reply Agent — 主入口
用法:
    python main.py                    # 启动全部服务
    python main.py --check-config     # 仅验证配置文件
    python main.py --no-dashboard     # 不启动 Web Dashboard
"""

import argparse
import signal
import sys
import threading
from pathlib import Path

# 确保项目根目录在 sys.path 中
PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import Settings, settings
from utils.logger import setup_logger, log


def parse_args():
    parser = argparse.ArgumentParser(description="微信自动AI回复Agent")
    parser.add_argument(
        "--check-config",
        action="store_true",
        help="仅验证 config.yaml 配置",
    )
    parser.add_argument(
        "--no-dashboard",
        action="store_true",
        help="不启动 Web Dashboard",
    )
    parser.add_argument(
        "--config",
        type=str,
        default="config.yaml",
        help="配置文件路径 (默认: config.yaml)",
    )
    return parser.parse_args()


def check_config(config_path: str) -> bool:
    """验证配置文件"""
    try:
        Settings.load(config_path)
        log.info("✅ config.yaml 验证通过")
        log.info(f"   Agent: {settings.agent.get('name')} v{settings.agent.get('version')}")
        log.info(f"   回复策略: {settings.reply_policy}")
        log.info(f"   默认动作: {settings.default_action}")
        log.info(f"   LLM: {settings.llm.get('provider')} / {settings.llm.get('model')}")
        log.info(f"   Dashboard: {settings.dashboard.get('host')}:{settings.dashboard.get('port')}")
        return True
    except Exception as e:
        log.error(f"❌ 配置验证失败: {e}")
        return False


def start_perception():
    """启动多模态感知模块"""
    from perception.perception_adapter import PerceptionAdapter
    adapter = PerceptionAdapter()
    adapter.start()
    return adapter


def start_mcp_server():
    """启动 wxauto-mcp Server"""
    # MCP Server 在 Python 3.13 + anyio 4.x 下存在线程兼容性问题,
    # unhandled exception 会杀死主进程。暂时禁用, 等 SDK 更新后再启用。
    log.info("MCP Server 已禁用 (Python 3.13 + anyio 兼容性)")
    return None


def start_agent_core():
    """启动 Agent 核心 (MCP Host + LLM Client + Send Engine)"""
    from agent.mcp_host import MCPHost
    from agent.llm_client import LLMClient
    from agent.context_manager import ContextManager
    from policy.policy_router import PolicyRouter
    from policy.state_machine import StateMachine
    from humanizer.send_engine import create_send_engine
    from dashboard.api import set_state_machine

    mcp_host = MCPHost()
    llm_client = LLMClient()
    ctx_mgr = ContextManager()
    policy_router = PolicyRouter()
    state_machine = StateMachine()

    # 创建拟人化发送引擎
    send_engine = create_send_engine(settings.humanizer)
    state_machine.set_send_engine(send_engine)

    # 将 state_machine 注入 Dashboard API, 使审批操作可以触发发送
    set_state_machine(state_machine)

    # 启动消息处理循环
    from agent.agent_loop import AgentLoop
    loop = AgentLoop(
        mcp_host=mcp_host,
        llm_client=llm_client,
        ctx_mgr=ctx_mgr,
        policy_router=policy_router,
        state_machine=state_machine,
    )
    loop.set_send_engine(send_engine)

    threading.Thread(
        target=loop.run,
        name="agent-loop",
        daemon=True,
    ).start()
    log.info("Agent 核心已启动 (含发送引擎)")
    return loop


def start_dashboard():
    """启动 Web Dashboard (FastAPI + WebSocket)"""
    from dashboard.api import create_app
    import uvicorn

    dash_cfg = settings.dashboard
    app = create_app()

    def _run():
        uvicorn.run(
            app,
            host=dash_cfg.get("host", "127.0.0.1"),
            port=dash_cfg.get("port", 8080),
            log_level="warning",
        )

    threading.Thread(
        target=_run,
        name="dashboard",
        daemon=True,
    ).start()
    log.info(
        f"Dashboard 已启动 → http://{dash_cfg.get('host', '127.0.0.1')}:{dash_cfg.get('port', 8080)}"
    )


def start_tray_notify():
    try:
        from plyer import notification
        from policy.db import db
        import time, threading
        def _tray_loop():
            last_count = 0
            while True:
                count = db.get_pending_count()
                if count > last_count:
                    notification.notify(
                        title='微信AI Agent',
                        message=f'新待确认消息 ({count}条)',
                        timeout=5
                    )
                last_count = count
                time.sleep(5)
        threading.Thread(target=_tray_loop, daemon=True).start()
        log.info('系统托盘通知已启动')
    except Exception as e:
        log.debug(f'系统托盘通知不可用: {e}')


def start_health_monitor():
    """启动健康监控"""
    from monitor.health_check import HealthMonitor
    monitor = HealthMonitor()
    threading.Thread(
        target=monitor.run,
        name="health-monitor",
        daemon=True,
    ).start()
    log.info("健康监控已启动")
    return monitor


def setup_signal_handlers(shutdown_event: threading.Event):
    """注册优雅退出信号"""
    def _handler(signum, frame):
        log.info(f"收到信号 {signum}, 正在优雅退出...")
        shutdown_event.set()

    signal.signal(signal.SIGINT, _handler)
    signal.signal(signal.SIGTERM, _handler)


def main():
    args = parse_args()

    # -------- 仅验证配置 --------
    if args.check_config:
        ok = check_config(args.config)
        sys.exit(0 if ok else 1)

    # -------- 加载配置 --------
    try:
        Settings.load(args.config)
    except Exception as e:
        print(f"❌ 配置加载失败: {e}", file=sys.stderr)
        sys.exit(1)

    log.info("=" * 60)
    mode = settings.perception.get("mode", "pure_cv")
    log.info(f"🚀 {settings.agent.get('name')} v{settings.agent.get('version')} 启动中...")
    log.info(f"   感知模式: {mode}")
    log.info(f"   微信版本要求: 4.0+ (Pure CV 视觉感知)")
    log.info("=" * 60)

    shutdown_event = threading.Event()
    setup_signal_handlers(shutdown_event)

    # -------- 按序启动各模块 --------
    try:
        # 4. Web Dashboard (最先启动, 不受其他模块阻塞)
        if not args.no_dashboard:
            start_dashboard()
            log.info("[1/5] Web Dashboard 就绪")
        else:
            log.info("[1/5] Web Dashboard 已跳过 (--no-dashboard)")

        # 1. 多模态感知
        perception_adapter = start_perception()
        log.info("[2/5] 多模态感知适配器 就绪")

        # 2. MCP Server
        try:
            mcp_server = start_mcp_server()
            log.info("[3/5] MCP Server 就绪")
        except Exception:
            log.warning("[3/5] MCP Server 启动失败 (非致命)")

        # 3. Agent 核心
        agent_loop = start_agent_core()
        agent_loop.set_perception(perception_adapter)
        log.info("[4/5] Agent 核心 就绪")

        # 5. 健康监控
        health_monitor = start_health_monitor()
        start_tray_notify()
        log.info("[5/5] 健康监控 就绪")

        log.info("=" * 60)
        log.info("✅ 全部模块启动完成, Agent 正在监控微信消息...")
        log.info("   按 Ctrl+C 优雅退出")
        log.info("=" * 60)

        # 阻塞主线程, 等待退出信号
        shutdown_event.wait()

    except Exception as e:
        log.exception(f"启动失败: {e}")
        sys.exit(1)
    finally:
        log.info("Agent 已停止")


if __name__ == "__main__":
    main()
