"""Central Jarvis Orchestrator — single unified brain for Phase 1 and beyond.

Coordinates:
- Configuration & logging
- Dynamic Ollama/Qwen local model detection (via ModelManager)
- SQLite conversation memory & retrieval
- MCP tool registry & validated executor (with PermissionManager & ActionValidator)
- Optional local voice subsystem interfaces (VoiceManager)
- Event bus & single-session task guard
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ai.llm_client import BaseLLMProvider, LLMClient, LLMProviderError
from ai.model_manager import ModelManager
from ai.ollama_provider import OllamaProvider
from ai.prompts import build_system_prompt
from core.action_registry import ActionRegistry
from core.config_loader import ConfigLoader, JarvisConfig
from core.event_manager import EventManager
from core.intent_router import IntentRouter, IntentType
from core.model_detector import ModelDetectionResult
from core.task_manager import TaskManager
from mcp.mcp_manager import MCPManager
from memory.conversation_memory import ConversationMemory, SessionInfo
from memory.database import LocalDatabase
from memory.retrieval import MemoryRetriever
from security.action_validator import ActionValidator
from security.permission_manager import PermissionManager
from utils.diagnostics import StartupTimer, collect_system_diagnostics
from utils.logger import setup_logger
from voice.voice_manager import VoiceManager


@dataclass(frozen=True)
class StartupReport:
    ollama_connected: bool
    ollama_status_label: str
    model_status_label: str
    voice_status_label: str
    mcp_status_label: str
    session_id: str
    startup_ms: float
    detection: ModelDetectionResult


@dataclass(frozen=True)
class TurnResult:
    response_text: str
    should_exit: bool = False
    used_tool: str | None = None
    model_name: str | None = None
    latency_ms: float = 0.0


class JarvisOrchestrator:
    """Single central orchestrator managing all Jarvis subsystems."""

    def __init__(
        self,
        project_root: Path | str,
        llm_provider: BaseLLMProvider | None = None,
    ) -> None:
        self.project_root = Path(project_root).resolve()
        self.timer = StartupTimer()
        self.config_loader = ConfigLoader(self.project_root)
        self.config: JarvisConfig = self.config_loader.load_all()
        self.timer.mark("config_loaded")

        # 1. Logging
        storage_cfg = self.config.settings.get("storage", {})
        log_cfg = self.config.settings.get("logging", {})
        log_path = self.config_loader.resolve_path(
            str(storage_cfg.get("log_file", "data/logs/jarvis.log"))
        )
        self.logger: logging.Logger = setup_logger(
            name="jarvis",
            log_file=log_path,
            level=str(log_cfg.get("level", "INFO")),
            max_bytes=int(log_cfg.get("max_bytes", 2_097_152)),
            backup_count=int(log_cfg.get("backup_count", 3)),
            console_errors_only=bool(log_cfg.get("console_errors_only", True)),
        )

        # 2. Core event & task primitives
        self.events = EventManager(logger=self.logger)
        resources_cfg = self.config.settings.get("resources", {})
        self.task_manager = TaskManager(
            single_active_session=bool(resources_cfg.get("single_active_llm_session", True))
        )
        self.intent_router = IntentRouter()
        self.actions = ActionRegistry()

        # 3. Security & MCP tool foundation
        self.permissions = PermissionManager(self.config.permissions)
        self.validator = ActionValidator(max_arg_length=self.permissions.max_argument_length)
        self.mcp = MCPManager(
            permission_manager=self.permissions,
            action_validator=self.validator,
            logger=self.logger,
        )

        # 4. Local SQLite memory foundation
        db_path = self.config_loader.resolve_path(
            str(storage_cfg.get("database_path", "data/jarvis.db"))
        )
        memory_cfg = self.config.settings.get("memory", {})
        self.database = LocalDatabase(db_path=db_path)
        self.memory = ConversationMemory(
            database=self.database,
            max_context_messages=int(memory_cfg.get("max_context_messages", 12)),
        )
        self.retriever = MemoryRetriever(database=self.database)
        self.current_session: SessionInfo | None = None

        # 5. Local LLM provider & ModelManager
        provider = llm_provider or self._build_default_provider()
        self.llm_client = LLMClient(provider=provider)
        selected_model_file = str(
            storage_cfg.get("selected_model_file", "data/selected_model.json")
        )
        self.model_manager = ModelManager(
            llm_client=self.llm_client,
            models_config=self.config.models,
            config_loader=self.config_loader,
            selected_model_file=selected_model_file,
        )

        # 6. Optional local voice manager (never required for text mode)
        self.voice = VoiceManager(
            voice_config=self.config.voice,
            project_root=self.project_root,
            orchestrator_callback=self._handle_voice_transcript,
            logger=self.logger,
        )

        self._startup_report: StartupReport | None = None
        self._register_commands()

    def _build_default_provider(self) -> BaseLLMProvider:
        providers_cfg = self.config.models.get("providers", {})
        ollama_cfg = providers_cfg.get("ollama", {})
        return OllamaProvider(
            base_url=str(ollama_cfg.get("base_url", "http://127.0.0.1:11434")),
            connect_timeout=float(ollama_cfg.get("connect_timeout_seconds", 3.0)),
            request_timeout=float(ollama_cfg.get("request_timeout_seconds", 120.0)),
            default_options=dict(ollama_cfg.get("options", {})),
        )

    def initialize(self, session_id: str | None = None) -> StartupReport:
        """Initialize MCP, local LLM auto-detection, memory session, and optional voice."""
        self.logger.info("Initializing Jarvis Phase 1 orchestrator...")

        self.mcp.initialize()
        self.timer.mark("mcp_initialized")

        detection = self.model_manager.detect_and_select()
        self.timer.mark("model_detected")

        selected_name = detection.selected_model.name if detection.selected_model else None

        if session_id:
            existing = self.memory.get_session(session_id)
            if existing is not None:
                self.current_session = existing
            else:
                self.current_session = self.memory.create_session(
                    title="Terminal Session",
                    model_name=selected_name,
                    session_id=session_id,
                )
        else:
            self.current_session = self.memory.create_session(
                title="Terminal Session",
                model_name=selected_name,
            )
        self.timer.mark("memory_ready")

        if detection.service_running:
            ver = f" (v{detection.service_version})" if detection.service_version else ""
            ollama_label = f"Connected{ver}"
        elif detection.ollama_installed:
            ollama_label = "Installed, service not running"
        else:
            ollama_label = "Unavailable (not detected)"

        if detection.selected_model is not None:
            size_part = (
                f", {detection.selected_model.size_gb} GB"
                if detection.selected_model.size_gb > 0
                else ""
            )
            model_label = f"{detection.selected_model.name} ({detection.selection_reason}{size_part})"
        else:
            model_label = "No local model selected"

        voice_label = self.voice.short_status_label()
        mcp_count = len(self.mcp.registry.list_tools())
        mcp_label = f"Initialized ({mcp_count} read-only tools)"

        total_ms = self.timer.total_ms()
        self._startup_report = StartupReport(
            ollama_connected=detection.service_running,
            ollama_status_label=ollama_label,
            model_status_label=model_label,
            voice_status_label=voice_label,
            mcp_status_label=mcp_label,
            session_id=self.current_session.id,
            startup_ms=total_ms,
            detection=detection,
        )

        self.events.emit(
            "startup",
            {
                "ollama_connected": detection.service_running,
                "selected_model": selected_name,
                "startup_ms": total_ms,
            },
        )
        self.logger.info(
            "Jarvis startup completed in %.2f ms | Ollama=%s | Model=%s | Voice=%s",
            total_ms,
            ollama_label,
            selected_name or "none",
            voice_label,
        )
        return self._startup_report

    def handle_input(self, user_text: str) -> TurnResult:
        """Process a single user text turn through routing, tools, or local LLM."""
        if self.current_session is None:
            self.initialize()
        assert self.current_session is not None

        intent = self.intent_router.route(user_text)
        if intent.intent_type == IntentType.EMPTY:
            return TurnResult(response_text="")

        self.events.emit("user_input", {"text": intent.raw_text, "type": intent.intent_type.value})

        if intent.intent_type == IntentType.COMMAND:
            return self._handle_command(intent.command or "", intent.command_args)

        if intent.intent_type == IntentType.TOOL_REQUEST and intent.tool_name:
            tool_result = self.mcp.execute_tool(intent.tool_name, intent.tool_args)
            self.memory.add_message(self.current_session.id, "user", intent.raw_text)
            if tool_result.success:
                formatted = self._format_tool_output(intent.tool_name, tool_result.output)
            else:
                formatted = f"I could not run '{intent.tool_name}': {tool_result.error}"
            self.memory.add_message(
                self.current_session.id,
                "assistant",
                formatted,
                model_name="mcp-tool",
            )
            return TurnResult(
                response_text=formatted,
                used_tool=intent.tool_name,
                latency_ms=tool_result.duration_ms,
            )

        # Standard local LLM conversation turn
        if not self.model_manager.is_ready:
            return TurnResult(
                response_text=(
                    "Local LLM is not currently connected. Start Ollama (or verify a local model "
                    "is installed with 'ollama list'), then run /model refresh."
                )
            )

        task = self.task_manager.begin_task("llm_chat")
        try:
            self.memory.add_message(self.current_session.id, "user", intent.raw_text)

            active_model = self.model_manager.active_model
            tool_names = [t.name for t in self.mcp.registry.list_tools()]
            system_prompt = build_system_prompt(
                active_model_name=active_model.name if active_model else None,
                available_tool_names=tool_names,
            )
            messages = self.memory.to_llm_messages(
                session_id=self.current_session.id,
                system_prompt=system_prompt,
            )

            chat_resp = self.model_manager.chat(messages=messages)
            reply_text = chat_resp.content or "(The local model returned an empty response.)"
            self.memory.add_message(
                self.current_session.id,
                "assistant",
                reply_text,
                model_name=chat_resp.model,
            )
            self.events.emit(
                "assistant_response",
                {"model": chat_resp.model, "latency_ms": chat_resp.latency_ms},
            )
            self.task_manager.finish_task(task, status="completed")
            return TurnResult(
                response_text=reply_text,
                model_name=chat_resp.model,
                latency_ms=chat_resp.latency_ms,
            )
        except LLMProviderError as exc:
            self.task_manager.finish_task(task, status="failed")
            self.logger.error("Local LLM error: %s", exc)
            return TurnResult(
                response_text=(
                    f"Could not get a response from local Ollama: {exc}\n"
                    "Check that Ollama is running and run /status to diagnose."
                )
            )
        except Exception as exc:
            self.task_manager.finish_task(task, status="failed")
            self.logger.error("Unexpected orchestrator error: %s", exc)
            return TurnResult(response_text=f"Internal error while handling request: {exc}")

    def _handle_voice_transcript(self, transcript: str) -> str:
        """Callback entry point for future local Pipecat voice frames."""
        result = self.handle_input(transcript)
        return result.response_text

    def _register_commands(self) -> None:
        self.actions.register("/help", "Show available Jarvis commands", self._cmd_help)
        self.actions.register("/status", "Display Ollama, model, MCP, memory, and host status", self._cmd_status)
        self.actions.register(
            "/model",
            "Inspect local models, refresh detection (/model refresh), or switch (/model <name>)",
            self._cmd_model,
        )
        self.actions.register("/voice", "Inspect optional local voice subsystem configuration", self._cmd_voice)
        self.actions.register("/tools", "List registered MCP tools and security tiers", self._cmd_tools)
        self.actions.register("/history", "Show recent messages saved in SQLite for this session", self._cmd_history)
        self.actions.register("/clear", "Clear messages from the current session", self._cmd_clear)
        self.actions.register("/exit", "Exit Jarvis cleanly", self._cmd_exit)

    def _handle_command(self, command: str, args: list[str]) -> TurnResult:
        if command in ("/exit", "/quit"):
            return TurnResult(response_text="Shutting down Jarvis. Goodbye.", should_exit=True)

        action = self.actions.get(command)
        if action is None:
            return TurnResult(
                response_text=f"Unknown command '{command}'. Type /help to see available commands."
            )
        return TurnResult(response_text=action.handler(args))

    def _cmd_help(self, _args: list[str]) -> str:
        lines = ["Available commands:"]
        for action in self.actions.list_actions():
            lines.append(f"  {action.name:<10} - {action.description}")
        return "\n".join(lines)

    def _cmd_status(self, _args: list[str]) -> str:
        detection = self.model_manager.last_detection or self.model_manager.detect_and_select()
        sys_info = collect_system_diagnostics()
        ram_text = f"{sys_info['total_ram_gb']} GB" if sys_info["total_ram_gb"] else "Unknown"
        session_id = self.current_session.id if self.current_session else "none"
        msg_count = (
            len(self.memory.get_recent_messages(session_id, limit=1000))
            if self.current_session
            else 0
        )
        active = self.model_manager.active_model.name if self.model_manager.active_model else "None"
        mcp_status = self.mcp.status_summary()

        lines = [
            "Jarvis System Status:",
            f"  Provider   : {self.llm_client.provider_name} ({'Connected' if detection.service_running else 'Offline'})",
            f"  Ollama CLI : {detection.ollama_binary_path or 'Not found in PATH'}",
            f"  Model      : {active}",
            f"  Installed  : {len(detection.available_models)} local model(s)",
            f"  Voice      : {self.voice.short_status_label()}",
            f"  MCP Tools  : {mcp_status['registered_tool_count']} registered ({', '.join(mcp_status['registered_tools'])})",
            f"  Memory DB  : {self.database.db_path} (session={session_id}, messages={msg_count})",
            f"  Host       : {sys_info['os']} {sys_info['os_release']} | Python {sys_info['python_version']} | CPUs={sys_info['cpu_count']} | RAM={ram_text}",
            f"  Startup    : {self._startup_report.startup_ms if self._startup_report else 0.0} ms",
        ]
        if detection.error_message:
            lines.append(f"  Notice     : {detection.error_message}")
        return "\n".join(lines)

    def _cmd_model(self, args: list[str]) -> str:
        if args and args[0].lower() == "refresh":
            detection = self.model_manager.detect_and_select()
            if detection.selected_model:
                return f"Refreshed Ollama models. Selected: {detection.selected_model.name} ({detection.selection_reason})."
            return detection.error_message or "No local models detected."

        if args:
            target = " ".join(args).strip()
            _, message = self.model_manager.select_model(target)
            return message

        detection = self.model_manager.last_detection or self.model_manager.detect_and_select()
        active = self.model_manager.active_model.name if self.model_manager.active_model else "None"
        lines = [f"Active model: {active}"]
        if not detection.available_models:
            lines.append("No locally installed Ollama models detected.")
            if detection.instructions:
                lines.extend(f"  - {step}" for step in detection.instructions)
            return "\n".join(lines)

        lines.append("Installed local models:")
        for m in detection.available_models:
            marker = "*" if m.name == active else " "
            meta = ", ".join(filter(None, [m.parameter_size, m.quantization, f"{m.size_gb} GB" if m.size_gb else ""]))
            suffix = f" ({meta})" if meta else ""
            lines.append(f"  {marker} {m.name}{suffix}")
        lines.append("Tip: Use '/model <installed_name>' to switch or '/model refresh' to re-scan.")
        return "\n".join(lines)

    def _cmd_voice(self, _args: list[str]) -> str:
        report = self.voice.detailed_report()
        lines = [
            f"Voice Subsystem: {report['summary']}",
            f"  Master enabled : {report['enabled']}",
            f"  Wake phrase    : {report['wake_phrase']}",
            f"  Audio backend  : {'sounddevice installed' if report['audio']['sounddevice_installed'] else 'sounddevice not installed'}",
            "  Components:",
        ]
        for comp in report["components"]:
            state = "READY" if comp["ready"] else ("ENABLED (NOT READY)" if comp["enabled"] else "DISABLED")
            lines.append(f"    - {comp['name']} [{comp['engine']}]: {state} — {comp['detail']}")
        lines.append("Edit config/voice.yaml to configure local Whisper.cpp, Piper, openWakeWord, and Pipecat paths.")
        return "\n".join(lines)

    def _cmd_tools(self, _args: list[str]) -> str:
        schemas = self.mcp.discover_tools()
        lines = [f"Registered MCP Tools ({len(schemas)}):"]
        for schema in schemas:
            lines.append(
                f"  - {schema['name']} [{schema['permission_tier']}] ({schema['source']}): {schema['description']}"
            )
        return "\n".join(lines)

    def _cmd_history(self, _args: list[str]) -> str:
        if self.current_session is None:
            return "No active session."
        messages = self.memory.get_recent_messages(self.current_session.id, limit=10)
        if not messages:
            return "No messages recorded in this session yet."
        lines = [f"Recent history (session {self.current_session.id}):"]
        for msg in messages:
            speaker = "You" if msg.role == "user" else "Jarvis"
            lines.append(f"  [{msg.created_at}] {speaker}: {msg.content}")
        return "\n".join(lines)

    def _cmd_clear(self, _args: list[str]) -> str:
        if self.current_session is None:
            return "No active session."
        removed = self.memory.clear_session_messages(self.current_session.id)
        return f"Cleared {removed} message(s) from current session {self.current_session.id}."

    @staticmethod
    def _cmd_exit(_args: list[str]) -> str:
        return "Shutting down Jarvis. Goodbye."

    @staticmethod
    def _format_tool_output(tool_name: str, output: dict[str, Any]) -> str:
        if tool_name == "get_local_time" and "local_time" in output:
            return f"The current local time is {output['local_time']}."
        return json.dumps(output, indent=2)

    def shutdown(self) -> None:
        self.logger.info("Shutting down Jarvis orchestrator.")
        self.database.close()
