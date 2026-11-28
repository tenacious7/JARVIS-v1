"""JARVIS — Local-First Personal AI Assistant (Phase 1 Entry Point).

Launches the unified JarvisOrchestrator and provides a clean terminal interface
supporting text chat with locally installed Ollama models (auto-detecting Qwen),
diagnostic slash commands, SQLite history, and optional voice inspection.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Ensure JARVIS project root is on sys.path regardless of working directory
PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.orchestrator import JarvisOrchestrator, StartupReport


def render_startup_banner(report: StartupReport) -> str:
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
        "",
        "----------------------------------------",
    ]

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
        description="Jarvis — Local-First Personal AI Assistant (Phase 1)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run startup diagnostics (Ollama, models, voice, MCP, SQLite) and exit.",
    )
    parser.add_argument(
        "--session",
        type=str,
        default=None,
        help="Resume or create a specific local SQLite session ID.",
    )
    return parser.parse_args(argv)


def run_terminal_loop(orchestrator: JarvisOrchestrator) -> int:
    print("\nJarvis is ready. Type /help for commands or /exit to quit.\n")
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
        if result.should_exit:
            break

    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    orchestrator: JarvisOrchestrator | None = None
    try:
        orchestrator = JarvisOrchestrator(project_root=PROJECT_ROOT)
        report = orchestrator.initialize(session_id=args.session)
        print(render_startup_banner(report))

        if args.check:
            return 0 if report.ollama_connected else 2

        return run_terminal_loop(orchestrator)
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
