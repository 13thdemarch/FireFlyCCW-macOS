"""Minimal local command line entry point."""

from __future__ import annotations

import argparse
import os
import sys
from importlib.metadata import version
from pathlib import Path

from dotenv import load_dotenv

from fireflyccw import runtime


def reply_text(result: dict) -> str:
    from langchain_core.messages import AIMessage
    from fireflyccw.thinking import message_parts, split_thinking

    for message in reversed(result["messages"]):
        if isinstance(message, AIMessage) and not message.tool_calls:
            return split_thinking(message_parts(message, text_separator="\n")[1])[1].strip()
    return "本轮没有生成文字回复。"


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    parser = argparse.ArgumentParser(description="FireFlyCCW：Deep Agents 聊天 / 写作 / 编程底座")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="离线验证工具执行、checkpoint 和模式隔离，不请求模型 API")
    desktop = commands.add_parser("desktop", help="启动透明 Live2D 桌面窗口，无需 API Key")
    desktop.add_argument("--check", action="store_true", help="验证真实 WebGL 渲染后退出")
    desktop.add_argument("--screenshot", type=Path, help="--check 成功时保存 PNG 截图")
    for mode in ("chat", "writing", "code"):
        command = commands.add_parser(mode)
        command.add_argument("--session", default="default", help="会话名，重复使用可继续该会话")
        command.add_argument("--project", required=mode in {"writing", "code"}, help="项目名")
        if mode in {"writing", "code"}:
            command.add_argument("--workspace", type=Path, help="本地项目文件夹")
        command.add_argument("--message", help="发送一次消息后退出；不传则进入交互模式")
    args = parser.parse_args()
    env_file = os.environ.get("FIREFLY_ENV_FILE")
    if env_file:
        dotenv_path = Path(env_file).expanduser()
    elif (runtime.PROJECT_ROOT / "pyproject.toml").is_file():
        dotenv_path = runtime.PROJECT_ROOT / ".env"
    else:
        dotenv_path = Path.cwd() / ".env"
    load_dotenv(dotenv_path, override=False)
    runtime.configure_paths()
    try:
        if args.command == "desktop":
            if args.screenshot and not args.check:
                raise ValueError("--screenshot 需与 --check 一起使用。")
            from fireflyccw.desktop import run_desktop

            return run_desktop(check=args.check, screenshot=args.screenshot)
        if args.command == "check":
            from fireflyccw.smoke import run_check

            for package in ("deepagents", "langgraph", "langchain-openai", "langgraph-checkpoint-sqlite"):
                print(f"{package} {version(package)}")
            run_check()
            print("离线检查通过；未调用真实模型，未验证长期记忆、桌面界面或完整写作功能。")
            return 0
        workspace = {"workspace_dir": args.workspace} if getattr(args, "workspace", None) is not None else {}
        with runtime.open_agent(args.command, session=args.session, project=args.project, **workspace) as (agent, config):
            if args.message is not None:
                if not args.message.strip():
                    raise ValueError("--message 不能为空。")
                result = agent.invoke({"messages": [{"role": "user", "content": args.message}]}, config)
                print(reply_text(result))
                return 0
            print(f"FireFlyCCW / {args.command} / {args.session}；输入 /exit 退出。")
            while True:
                message = input("你> ").strip()
                if message == "/exit":
                    break
                if message:
                    result = agent.invoke({"messages": [{"role": "user", "content": message}]}, config)
                    print(f"\n助手> {reply_text(result)}\n")
        return 0
    except (EOFError, KeyboardInterrupt):
        print("\n已退出。")
        return 0
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    except Exception as error:
        # Provider exception strings can contain request details; omit them here.
        print(f"运行失败（{type(error).__name__}），请核对模型配置、连接和请求限制。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
