"""JARVIS — Local-First Personal AI Assistant Entry Point.

Launches the unified JarvisOrchestrator and serves the modern local desktop web GUI
on http://127.0.0.1:<port> by default (opened automatically in the browser), while
preserving `--cli` terminal mode and `--check` non-interactive diagnostics.
"""

from __future__ import annotations

import argparse
import sys
import threading
import webbrowser
from pathlib import Path

# Ensure JARVIS project root is on sys.path regardless of working directory
PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.orchestrator import JarvisOrchestrator, StartupReport
from server.web_server import start_web_server


def render_startup_banner(report: StartupReport, web_url: str | None = None) -> str:
    lines = [
        "========================================",
        "             JARVIS",
        "       LOCAL AI ASSISTANT",
        "========================================",
        "",
        "[ SYSTEM ] Initializing Jarvis...",
        "",
        f"[ OLLAMA ] {report.ollama_status_label}",
        f"[ MODEL  ] {report.model_status_label}",
        f"[ VOICE  ] {report.voice_status_label}",
        f"[ MCP    ] {report.mcp_status_label}",
        f"[ MEMORY ] SQLite session {report.session_id} ({report.startup_ms} ms)",
    ]
    if web_url:
        lines.append(f"[ GUI    ] {web_url}")

    lines.extend(["", "----------------------------------------"])

    if report.detection.error_message:
        lines.append("")
        lines.append(f"[ NOTICE ] {report.detection.error_message}")
        for step in report.detection.instructions:
            lines.append(f"           - {step}")
        lines.append("")
        lines.append("----------------------------------------")

    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="jarvis",
        description="Jarvis — Local-First Personal AI Assistant",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run startup diagnostics (Ollama, models, voice, MCP, SQLite) and exit.",
    )
    parser.add_argument(
        "--cli",
        action="store_true",
        help="Launch Jarvis in terminal-only CLI mode instead of the local web GUI.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Localhost port for the Jarvis web interface (default: 8765).",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Start the local web server without opening a browser window automatically.",
    )
    parser.add_argument(
        "--session",
        type=str,
        default=None,
        help="Resume or create a specific local SQLite session ID.",
    )
    return parser.parse_args(argv)


def run_terminal_loop(orchestrator: JarvisOrchestrator) -> int:
    print("\nJarvis CLI is ready. Type /help for commands or /exit to quit.\n")
    while True:
        try:
            user_input = input("You: ")
        except (KeyboardInterrupt, EOFError):
            print("\nJarvis: Shutting down Jarvis. Goodbye.")
            break

        if not user_input.strip():
            continue

        result = orchestrator.handle_input(user_input)
        if result.response_text:
            print(f"\nJarvis: {result.response_text}\n")

        if result.pending_confirmation is not None:
            conf = result.pending_confirmation
            try:
                ans = input(f"Confirm '{conf.tool_name}' ({conf.summary})? [y/N]: ").strip().lower()
            except (KeyboardInterrupt, EOFError):
                ans = "n"
            resolved = orchestrator.resolve_confirmation(conf.id, approved=ans in ("y", "yes"))
            print(f"\nJarvis: {resolved.response_text}\n")

        if result.should_exit:
            break

    return 0


def run_gui_server(
    orchestrator: JarvisOrchestrator,
    report: StartupReport,
    port: int,
    open_browser: bool,
) -> int:
    server, actual_port = start_web_server(orchestrator=orchestrator, host="127.0.0.1", port=port)
    url = f"http://127.0.0.1:{actual_port}"
    print(render_startup_banner(report, web_url=url))
    print(f"\nJarvis GUI is running locally at {url}")
    print("Press Ctrl+C in this window to stop Jarvis cleanly.\n")

    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[ EXIT   ] Stopping Jarvis local server...")
    finally:
        server.shutdown()
        server.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    orchestrator: JarvisOrchestrator | None = None
    try:
        orchestrator = JarvisOrchestrator(project_root=PROJECT_ROOT)
        report = orchestrator.initialize(session_id=args.session)

        if args.check:
            print(render_startup_banner(report))
            return 0 if report.ollama_connected else 2

        startup_prefs = orchestrator.user_settings.get("startup", {})
        use_cli = args.cli or str(startup_prefs.get("default_mode", "gui")).lower() == "cli"
        if use_cli:
            print(render_startup_banner(report))
            return run_terminal_loop(orchestrator)

        port = int(args.port or startup_prefs.get("port", 8765))
        open_browser = (not args.no_browser) and bool(startup_prefs.get("open_browser_on_launch", True))
        return run_gui_server(orchestrator, report, port=port, open_browser=open_browser)
    except FileNotFoundError as exc:
        print(f"\n[ ERROR ] Missing configuration file: {exc}")
        return 1
    except Exception as exc:
        print(f"\n[ ERROR ] Fatal startup error: {exc}")
        return 1
    finally:
        if orchestrator is not None:
            orchestrator.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
