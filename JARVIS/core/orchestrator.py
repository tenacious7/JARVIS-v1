"""Central Jarvis Orchestrator — unified local brain for GUI, CLI, Voice, Memory, and MCP Tools.

Coordinates:
- Configuration, persisted user settings, and rotating redacted logging
- Dynamic Ollama/Qwen local model detection, streaming, and stop generation
- Real conversational memory (SQLite + FTS5 + summaries + user facts + reference resolution + task context)
- Structured JSON <tool_call> execution loop with loop guard & permission checks
- Pending user confirmation workflow (including two-stage graceful -> force process termination)
- Optional local voice subsystem (push-to-talk, Piper TTS, wake word)
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from agents.desktop.spotify_controller import SpotifyController
from agents.desktop.spotify_web_api import SpotifyWebAPIClient
from agents.web.chrome_dom_controller import ChromeDOMController
from ai.llm_client import BaseLLMProvider, LLMClient, LLMProviderError
from ai.model_manager import ModelManager
from ai.ollama_provider import OllamaProvider
from ai.prompts import build_system_prompt
from core.action_registry import ActionRegistry
from core.config_loader import ConfigLoader, JarvisConfig
from core.confirmation_manager import ConfirmationManager, PendingAction
from core.event_manager import EventManager
from core.intent_router import IntentRouter, IntentType
from core.jarvis_persona import witty_cancel_reply, witty_confirm_prompt
from core.model_detector import ModelDetectionResult
from core.settings_store import UserSettingsStore
from core.task_manager import TaskManager
from mcp.mcp_manager import MCPManager
from mcp.tool_executor import ToolExecutionResult
from memory.context_builder import ContextBuilder
from memory.conversation_memory import ConversationMemory, SessionInfo
from memory.database import LocalDatabase
from memory.retrieval import MemoryRetriever
from security.action_validator import ActionValidator
from security.permission_manager import PermissionManager, RiskLevel
from security.permission_store import PermissionStore
from utils.diagnostics import StartupTimer, collect_system_diagnostics
from utils.logger import setup_logger
from voice.voice_manager import VoiceManager

_TOOL_CALL_TAG_RE = re.compile(r"<tool_call>\s*(\{[\s\S]*?\})\s*</tool_call>", re.I)
_FENCED_TOOL_CALL_RE = re.compile(r"```(?:json)?\s*(\{[\s\S]*?\"tool\"\s*:[\s\S]*?\})\s*```", re.I)
_MAX_TOOL_LOOP_STEPS = 4

# Backwards-compatible alias for PendingAction
PendingConfirmation = PendingAction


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
    stopped: bool = False
    pending_confirmation: PendingAction | None = None
    tool_events: list[dict[str, Any]] = field(default_factory=list)


class JarvisOrchestrator:
    """Single central orchestrator managing all Jarvis subsystems."""

    def __init__(
        self,
        project_root: Path | str,
        llm_provider: BaseLLMProvider | None = None,
        spotify_controller: SpotifyController | None = None,
        spotify_web_api: SpotifyWebAPIClient | None = None,
        chrome_controller: ChromeDOMController | None = None,
        confirmation_ttl_seconds: float = 300.0,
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

        # 2. Persisted user settings
        settings_path = self.config_loader.resolve_path("data/user_settings.json")
        self.settings_store = UserSettingsStore(settings_path)
        self.user_settings: dict[str, Any] = self.settings_store.load()

        # 3. Core event, task, confirmation state machine, and clarification tracking
        self.events = EventManager(logger=self.logger)
        resources_cfg = self.config.settings.get("resources", {})
        self.task_manager = TaskManager(
            single_active_session=bool(resources_cfg.get("single_active_llm_session", True))
        )
        self.intent_router = IntentRouter()
        self.actions = ActionRegistry()
        self._cancel_event = threading.Event()
        self.confirmations = ConfirmationManager(default_ttl_seconds=confirmation_ttl_seconds)
        self._pending_clarifications: dict[str, dict[str, Any]] = {}

        # 4. Shared Local SQLite database (Conversational Memory + Persistent Permission Store)
        db_path = self.config_loader.resolve_path(
            str(storage_cfg.get("database_path", "data/jarvis.db"))
        )
        memory_cfg = self.config.settings.get("memory", {})
        user_mem_cfg = self.user_settings.get("memory", {})
        max_ctx = int(user_mem_cfg.get("max_context_messages", memory_cfg.get("max_context_messages", 16)))
        self.database = LocalDatabase(db_path=db_path)
        self.memory = ConversationMemory(
            database=self.database,
            max_context_messages=max_ctx,
        )
        self.retriever = MemoryRetriever(database=self.database)
        self.context_builder = ContextBuilder(
            memory=self.memory,
            retriever=self.retriever,
            allow_cross_session_recall=bool(user_mem_cfg.get("allow_cross_session_recall", True)),
        )
        self.current_session: SessionInfo | None = None

        # 5. Persistent Permission Store, Three-Level Permission Manager, & MCP Tool Layer
        self.permission_store = PermissionStore(self.database)
        self.permissions = PermissionManager(
            self.config.permissions,
            permission_store=self.permission_store,
        )
        self.validator = ActionValidator(max_arg_length=self.permissions.max_argument_length)
        workspace_dir = self.config_loader.resolve_path("data/workspace")
        self.spotify_web_api = spotify_web_api or SpotifyWebAPIClient(
            data_dir=self.project_root / "data",
        )
        effective_spotify = spotify_controller or SpotifyController(web_api=self.spotify_web_api)
        self.mcp = MCPManager(
            permission_manager=self.permissions,
            action_validator=self.validator,
            project_root=self.project_root,
            approved_directories=[workspace_dir],
            internet_search_enabled=bool(
                self.user_settings.get("tools", {}).get("internet_search_enabled", True)
            ),
            spotify_controller=effective_spotify,
            favourite_playlist_provider=self._get_saved_favourite_playlist,
            chrome_controller=chrome_controller,
            logger=self.logger,
        )

        # 6. Local LLM provider & ModelManager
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
        saved_temp = self.user_settings.get("model", {}).get("temperature")
        if saved_temp is not None:
            self.model_manager.set_temperature(float(saved_temp))

        # 7. Optional local voice manager (never required for text mode)
        self.voice = VoiceManager(
            voice_config=self.config.voice,
            project_root=self.project_root,
            orchestrator_callback=self._handle_voice_transcript,
            logger=self.logger,
        )
        if isinstance(self.user_settings.get("voice"), dict):
            self.voice.apply_settings(self.user_settings["voice"])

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
        self.logger.info("Initializing Jarvis orchestrator...")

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
                    title="New Conversation",
                    model_name=selected_name,
                    session_id=session_id,
                )
        else:
            existing_sessions = self.memory.list_sessions(limit=1)
            if existing_sessions:
                self.current_session = existing_sessions[0]
            else:
                self.current_session = self.memory.create_session(
                    title="New Conversation",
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
        mcp_label = f"Initialized ({mcp_count} registered tools)"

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
                "fts5_enabled": self.database.fts5_enabled,
            },
        )
        self.logger.info(
            "Jarvis startup completed in %.2f ms | Ollama=%s | Model=%s | FTS5=%s | Tools=%d",
            total_ms,
            ollama_label,
            selected_name or "none",
            self.database.fts5_enabled,
            mcp_count,
        )
        return self._startup_report

    # ------------------------------------------------------------------
    # Session & Settings Management
    # ------------------------------------------------------------------

    def ensure_session(self, session_id: str | None = None) -> SessionInfo:
        if session_id:
            existing = self.memory.get_session(session_id)
            if existing is not None:
                self.current_session = existing
                return existing
            model_name = self.model_manager.active_model.name if self.model_manager.active_model else None
            created = self.memory.create_session(model_name=model_name, session_id=session_id)
            self.current_session = created
            return created
        if self.current_session is None:
            model_name = self.model_manager.active_model.name if self.model_manager.active_model else None
            self.current_session = self.memory.create_session(model_name=model_name)
        return self.current_session

    def update_user_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        """Persist settings locally and apply live changes without restarting."""
        saved = self.settings_store.save(updates)
        self.user_settings = saved

        model_cfg = saved.get("model", {})
        if "temperature" in model_cfg:
            self.model_manager.set_temperature(float(model_cfg["temperature"]))
        if "active_model" in updates.get("model", {}) and updates["model"]["active_model"]:
            self.model_manager.select_model(str(updates["model"]["active_model"]))

        mem_cfg = saved.get("memory", {})
        if "max_context_messages" in mem_cfg:
            self.memory.set_max_context_messages(int(mem_cfg["max_context_messages"]))
        if "allow_cross_session_recall" in mem_cfg:
            self.context_builder.allow_cross_session_recall = bool(
                mem_cfg["allow_cross_session_recall"]
            )

        tools_cfg = saved.get("tools", {})
        if "internet_search_enabled" in tools_cfg:
            self.mcp.set_internet_search_enabled(bool(tools_cfg["internet_search_enabled"]))

        voice_cfg = saved.get("voice", {})
        if isinstance(voice_cfg, dict):
            self.voice.apply_settings(voice_cfg)

        self.logger.info("Updated local user settings.")
        return saved

    def get_live_status_snapshot(self) -> dict[str, Any]:
        """Return real, non-fabricated runtime status for the GUI & /status."""
        detection = self.model_manager.last_detection or self.model_manager.detect_and_select()
        sys_diag = collect_system_diagnostics(include_live_usage=True)
        active_model = self.model_manager.active_model
        return {
            "ollama": {
                "connected": detection.service_running,
                "installed": detection.ollama_installed,
                "version": detection.service_version,
                "binary_path": detection.ollama_binary_path,
                "error": detection.error_message,
                "instructions": detection.instructions,
            },
            "model": {
                "active": active_model.name if active_model else None,
                "size_gb": active_model.size_gb if active_model else 0.0,
                "selection_reason": detection.selection_reason,
                "temperature": self.model_manager.temperature,
                "available": [
                    {
                        "name": m.name,
                        "size_gb": m.size_gb,
                        "parameter_size": m.parameter_size,
                        "quantization": m.quantization,
                        "family": m.family,
                    }
                    for m in detection.available_models
                ],
            },
            "system": sys_diag,
            "voice": self.voice.detailed_report(),
            "mcp": self.mcp.status_summary(),
            "spotify": self.spotify_web_api.get_status(include_devices=False),
            "memory": {
                "database_path": str(self.database.db_path),
                "fts5_enabled": self.database.fts5_enabled,
                "session_count": len(self.memory.list_sessions(limit=500)),
                "fact_count": len(self.memory.list_facts(limit=100)),
                "max_context_messages": self.memory.max_context_messages,
                "allow_cross_session_recall": self.context_builder.allow_cross_session_recall,
            },
            "generating": self.task_manager.active_task is not None,
        }

    # ------------------------------------------------------------------
    # Generation Control & Confirmations
    # ------------------------------------------------------------------

    def stop_generation(self) -> bool:
        """Signal any active streaming LLM generation to stop immediately."""
        self._cancel_event.set()
        self.voice.stop_speaking()
        return True

    def _get_saved_favourite_playlist(self) -> str:
        for key in ("favourite_playlist", "favorite_playlist"):
            fact = self.memory.get_fact(key)
            if fact and fact.fact_value.strip():
                return fact.fact_value.strip()
        return ""

    def list_granted_permissions_snapshot(self) -> dict[str, Any]:
        """Return active remembered permissions, high-risk policies, and recent audit entries."""
        granted = self.permission_store.list_permissions(include_revoked=False)
        audit = self.permission_store.list_audit_log(limit=30)
        return {
            "permissions": [
                {
                    "id": p.id,
                    "tool_name": p.tool_name,
                    "scope_key": p.scope_key,
                    "scope_label": p.scope_label,
                    "risk_level": p.risk_level,
                    "created_at": p.created_at,
                    "expires_at": p.expires_at,
                    "last_used_at": p.last_used_at,
                }
                for p in granted
            ],
            "high_risk_policies": self.permissions.get_high_risk_policies(),
            "audit_log": [
                {
                    "id": a.id,
                    "timestamp": a.timestamp,
                    "action_type": a.action_type,
                    "tool_name": a.tool_name,
                    "scope_key": a.scope_key,
                    "risk_level": a.risk_level,
                    "pending_action_id": a.pending_action_id,
                    "detail": a.detail,
                }
                for a in audit
            ],
        }

    def create_pending_confirmation(
        self,
        session_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        warning: str = "",
        originating_request: str = "",
        ttl_seconds: float | None = None,
    ) -> PendingAction:
        risk = self.permissions.get_risk_level(tool_name, arguments)
        scope_key, scope_label = self.permissions.compute_scope(tool_name, arguments)
        summary = self._describe_guarded_action(tool_name, arguments)

        effective_warning = warning
        if not effective_warning and risk == RiskLevel.HIGH:
            effective_warning = (
                "HIGH RISK: This action is destructive or irreversible and always requires "
                "explicit confirmation immediately before execution."
            )
        elif not effective_warning and risk == RiskLevel.MEDIUM:
            effective_warning = (
                "MEDIUM RISK: This action modifies local files or running applications."
            )

        return self.confirmations.create_pending(
            session_id=session_id,
            tool_name=tool_name,
            arguments=arguments,
            originating_request=originating_request,
            scope_key=scope_key,
            scope_label=scope_label,
            risk_level=risk.value,
            summary=summary,
            warning=effective_warning,
            can_remember=(risk in (RiskLevel.LOW, RiskLevel.MEDIUM)),
            ttl_seconds=ttl_seconds,
        )

    def resolve_confirmation(
        self,
        confirmation_id: str,
        approved: bool,
        remember: bool | None = None,
    ) -> TurnResult:
        """Atomically execute (exactly once) or cancel a pending action by unique ID."""
        if not approved:
            pending, err = self.confirmations.cancel(confirmation_id)
            if err is not None:
                return TurnResult(response_text=err)
            assert pending is not None
            session = self.ensure_session(pending.session_id)
            self.permission_store.record_audit(
                action_type="cancelled",
                tool_name=pending.tool_name,
                scope_key=pending.scope_key,
                risk_level=pending.risk_level,
                pending_action_id=pending.id,
                detail=f"User cancelled pending action: {pending.scope_label}",
            )
            msg = witty_cancel_reply(pending.scope_label)
            self.memory.add_message(session.id, "assistant", msg, model_name="security")
            return TurnResult(response_text=msg)

        pending, err = self.confirmations.claim_for_execution(confirmation_id)
        if err is not None:
            if pending is not None:
                self.permission_store.record_audit(
                    action_type="denied",
                    tool_name=pending.tool_name,
                    scope_key=pending.scope_key,
                    risk_level=pending.risk_level,
                    pending_action_id=pending.id,
                    detail=err,
                )
            return TurnResult(response_text=err)

        assert pending is not None
        session = self.ensure_session(pending.session_id)

        result = self.mcp.execute_tool(
            tool_name=pending.tool_name,
            arguments=pending.arguments,
            user_confirmed=True,
        )
        self.confirmations.mark_executed(
            pending.id,
            note="success" if result.success else f"failed: {result.error}",
        )
        self._record_tool_in_task_context(session.id, pending.tool_name, pending.arguments, result)

        # Persist narrowly scoped approval for Low Risk (default) or explicitly requested Medium Risk.
        # NEVER persists High Risk approvals.
        should_remember = (
            (pending.risk_level == RiskLevel.LOW.value) if remember is None else bool(remember)
        )
        if result.success and should_remember and pending.risk_level in (
            RiskLevel.LOW.value,
            RiskLevel.MEDIUM.value,
        ):
            self.permissions.remember_approval(
                tool_name=pending.tool_name,
                arguments=pending.arguments,
                pending_action_id=pending.id,
            )

        self.permission_store.record_audit(
            action_type="executed" if result.success else "failed",
            tool_name=pending.tool_name,
            scope_key=pending.scope_key,
            risk_level=pending.risk_level,
            pending_action_id=pending.id,
            detail=f"Executed confirmed action '{pending.scope_label}' (success={result.success}).",
        )

        # Handle clarification returned by Spotify favourite playlist or Chrome profile selection
        if (
            pending.tool_name in ("spotify_control", "browser_open_chrome")
            and result.success
            and result.output.get("needs_clarification")
        ):
            clar_payload: dict[str, Any] = {
                "kind": str(result.output.get("clarification_kind") or "favourite_playlist"),
                "originating_request": pending.originating_request,
            }
            if pending.tool_name == "browser_open_chrome":
                clar_payload.update(
                    {
                        "profiles": result.output.get("profiles") or [],
                        "deferred_url": str(result.output.get("deferred_url") or ""),
                        "deferred_search_query": str(result.output.get("deferred_search_query") or ""),
                        "deferred_engine": str(result.output.get("deferred_engine") or "fast"),
                    }
                )
            self._pending_clarifications[session.id] = clar_payload
            msg = str(result.output.get("detail") or "Please provide more detail.")
            self.memory.add_message(session.id, "assistant", msg, model_name="mcp-tool")
            return TurnResult(response_text=msg, used_tool=pending.tool_name, latency_ms=result.duration_ms)

        # Two-stage safety: if graceful process termination did not close it, ask a SECOND time before force kill (HIGH RISK)
        if (
            pending.tool_name == "stop_process"
            and result.success
            and result.output.get("requires_force_confirmation")
        ):
            force_args = dict(pending.arguments)
            force_args["force"] = True
            next_confirm = self.create_pending_confirmation(
                session_id=session.id,
                tool_name="stop_process",
                arguments=force_args,
                originating_request=pending.originating_request,
                warning=(
                    "HIGH RISK: Graceful termination did not close the process. "
                    "Force termination may cause unsaved work to be lost and cannot be remembered."
                ),
            )
            msg = (
                f"Graceful close did not terminate `{pending.arguments.get('process_name') or 'PID ' + str(pending.arguments.get('pid'))}`.\n"
                f"Detail: {result.output.get('detail')}\n\n"
                "Do you want to force-terminate this process?"
            )
            self.memory.add_message(session.id, "assistant", msg, model_name="mcp-tool")
            return TurnResult(
                response_text=msg,
                used_tool=pending.tool_name,
                pending_confirmation=next_confirm,
            )

        if result.success:
            formatted = self._format_tool_output(pending.tool_name, result.output)
        else:
            formatted = f"Action {pending.tool_name} failed or was blocked: {result.error}"

        self.memory.add_message(session.id, "assistant", formatted, model_name="mcp-tool")
        return TurnResult(
            response_text=formatted,
            used_tool=pending.tool_name,
            latency_ms=result.duration_ms,
            tool_events=[
                {
                    "id": f"tool_{uuid.uuid4().hex[:8]}",
                    "tool": pending.tool_name,
                    "label": self._human_tool_label(pending.tool_name, pending.arguments),
                    "arguments": pending.arguments,
                    "success": result.success,
                    "duration_ms": result.duration_ms,
                    "summary": self._summarize_tool_result(pending.tool_name, result),
                }
            ],
        )

    def _try_resolve_pending_confirmation_text(
        self,
        session_id: str,
        user_text: str,
        store_user_message: bool = True,
    ) -> TurnResult | None:
        """Intercept natural confirmation/cancellation replies directly without invoking the LLM."""
        pending = self.confirmations.get_active_for_session(session_id)
        if pending is None:
            return None

        reply_kind = self.confirmations.classify_reply(user_text)
        if reply_kind is None:
            return None

        if store_user_message:
            self.memory.add_message(session_id, "user", user_text.strip())

        if reply_kind == "approve":
            # Default: remember Level 1 Low Risk approvals; Level 2 Medium & Level 3 High default to single-use
            remember_default = pending.risk_level == RiskLevel.LOW.value
            return self.resolve_confirmation(
                pending.id,
                approved=True,
                remember=remember_default,
            )

        return self.resolve_confirmation(pending.id, approved=False)

    def _try_resolve_clarification_text(
        self,
        session_id: str,
        user_text: str,
        store_user_message: bool = True,
    ) -> TurnResult | None:
        """Resolve an active single-turn clarification (e.g., music source or favourite playlist)."""
        pending_clar = self._pending_clarifications.get(session_id)
        if not pending_clar:
            return None

        cleaned = user_text.strip()
        if not cleaned or cleaned.startswith("/"):
            return None

        if self.confirmations.classify_reply(cleaned) == "cancel":
            self._pending_clarifications.pop(session_id, None)
            if store_user_message:
                self.memory.add_message(session_id, "user", cleaned)
            msg = "Okay, cancelled that request."
            self.memory.add_message(session_id, "assistant", msg, model_name="orchestrator")
            return TurnResult(response_text=msg)

        kind = pending_clar.get("kind")

        if kind == "music_source":
            lower = cleaned.lower()
            if "spotify" in lower:
                self._pending_clarifications.pop(session_id, None)
                self.memory.update_task_context(
                    session_id=session_id,
                    discussed_entities={"music_source": "spotify", "last_application": "spotify"},
                )
                return self._run_direct_tool_turn(
                    session_id=session_id,
                    user_text=cleaned,
                    tool_name="spotify_control",
                    tool_args={"action": "play"},
                    store_user_message=store_user_message,
                )
            # Clear stale clarification if the user switched topics
            if len(cleaned.split()) > 5:
                self._pending_clarifications.pop(session_id, None)
                return None
            self._pending_clarifications.pop(session_id, None)
            if store_user_message:
                self.memory.add_message(session_id, "user", cleaned)
            msg = (
                f"Currently Jarvis has dedicated local playback integration for Spotify. "
                f"To use '{cleaned}', tell me if you want to open an approved app or website instead."
            )
            self.memory.add_message(session_id, "assistant", msg, model_name="orchestrator")
            return TurnResult(response_text=msg)

        if kind == "favourite_playlist":
            # If user asked an unrelated question, don't overwrite favourite playlist
            if cleaned.endswith("?") and "spotify.com" not in cleaned.lower():
                self._pending_clarifications.pop(session_id, None)
                return None
            self._pending_clarifications.pop(session_id, None)
            self.memory.set_fact(
                fact_key="favourite_playlist",
                fact_value=cleaned,
                category="music",
                source_session_id=session_id,
            )
            self.memory.update_task_context(
                session_id=session_id,
                discussed_entities={"last_playlist": cleaned, "music_source": "spotify"},
            )
            return self._run_direct_tool_turn(
                session_id=session_id,
                user_text=cleaned,
                tool_name="spotify_control",
                tool_args={"action": "play_favourite", "query": cleaned},
                store_user_message=store_user_message,
            )

        if kind == "chrome_profile":
            # If the user pivoted to an unrelated question, clear the stale prompt
            if cleaned.endswith("?") and len(cleaned.split()) > 4:
                self._pending_clarifications.pop(session_id, None)
                return None
            self._pending_clarifications.pop(session_id, None)
            # Extract clean profile choice ("use Work profile" -> "Work", "2" -> "2")
            choice = re.sub(
                r"^\s*(?:please\s+)?(?:open|use|choose|pick|select|launch)\s+(?:the\s+)?",
                "",
                cleaned,
                flags=re.I,
            ).strip()
            choice = re.sub(r"\s+please\s*[.!?]?$", "", choice, flags=re.I).strip().rstrip(".!?")
            controller = self.mcp.browser_plugin.controller
            live_profiles = controller.discover_chrome_profiles()
            matched = controller.match_profile(choice, live_profiles)
            chosen_profile = matched.profile_dir if matched is not None else (choice or cleaned)
            next_args: dict[str, Any] = {"profile": chosen_profile}
            if pending_clar.get("deferred_url"):
                next_args["url"] = str(pending_clar["deferred_url"])
            if pending_clar.get("deferred_search_query"):
                next_args["search_query"] = str(pending_clar["deferred_search_query"])
                next_args["engine"] = str(pending_clar.get("deferred_engine") or "fast")
            return self._run_direct_tool_turn(
                session_id=session_id,
                user_text=cleaned,
                tool_name="browser_open_chrome",
                tool_args=next_args,
                store_user_message=store_user_message,
            )

        return None

    # ------------------------------------------------------------------
    # Unified Chat Execution (Sync & Streaming)
    # ------------------------------------------------------------------

    def handle_input(self, user_text: str, session_id: str | None = None) -> TurnResult:
        """Process a single user text turn through confirmation resolution, routing, tools, memory, or LLM."""
        session = self.ensure_session(session_id)

        # Step 0: Resolve active pending confirmation directly (NEVER loop "yes" back through LLM)
        conf_res = self._try_resolve_pending_confirmation_text(session.id, user_text, store_user_message=True)
        if conf_res is not None:
            return conf_res

        # Step 0b: Resolve active conversational clarification (e.g., music source or favourite playlist)
        clar_res = self._try_resolve_clarification_text(session.id, user_text, store_user_message=True)
        if clar_res is not None:
            return clar_res

        task_ctx = self.memory.get_task_context(session.id)
        intent = self.intent_router.route(user_text, discussed_entities=task_ctx.discussed_entities)

        if intent.intent_type == IntentType.EMPTY:
            return TurnResult(response_text="")

        self.events.emit("user_input", {"text": intent.raw_text, "type": intent.intent_type.value})

        if intent.intent_type == IntentType.COMMAND:
            return self._handle_command(intent.command or "", intent.command_args)

        if intent.intent_type == IntentType.CLARIFICATION and intent.clarification_kind:
            self.memory.add_message(session.id, "user", intent.raw_text)
            self._pending_clarifications[session.id] = {
                "kind": intent.clarification_kind,
                "originating_request": intent.raw_text,
            }
            self.memory.add_message(session.id, "assistant", intent.clarification_prompt, model_name="orchestrator")
            return TurnResult(response_text=intent.clarification_prompt)

        if intent.intent_type == IntentType.TOOL_REQUEST and intent.tool_name:
            return self._run_direct_tool_turn(session.id, intent.raw_text, intent.tool_name, intent.tool_args)

        # Standard conversational turn with full memory context & structured JSON tool loop
        if not self.model_manager.is_ready:
            return TurnResult(
                response_text=(
                    "Local LLM is not currently connected. Start Ollama (or verify a local model "
                    "is installed with 'ollama list'), then refresh models in Settings or run /model refresh."
                )
            )

        self._cancel_event.clear()
        task = self.task_manager.begin_task("llm_chat")
        try:
            self.memory.add_message(session.id, "user", intent.raw_text)
            final_text, model_name, latency_ms, tool_events, pending_conf = self._run_llm_with_tools(
                session_id=session.id,
                user_text=intent.raw_text,
            )
            self.memory.add_message(
                session.id,
                "assistant",
                final_text,
                model_name=model_name,
                metadata={"tool_events": tool_events} if tool_events else None,
            )
            self._update_task_query_if_substantive(session.id, intent.raw_text)
            self.events.emit(
                "assistant_response",
                {"model": model_name, "latency_ms": latency_ms},
            )
            self.task_manager.finish_task(task, status="completed")
            return TurnResult(
                response_text=final_text,
                model_name=model_name,
                latency_ms=latency_ms,
                used_tool=tool_events[-1]["tool"] if tool_events else None,
                pending_confirmation=pending_conf,
                tool_events=tool_events,
            )
        except LLMProviderError as exc:
            self.task_manager.finish_task(task, status="failed")
            self.logger.error("Local LLM error: %s", exc)
            return TurnResult(
                response_text=(
                    f"Could not get a response from local Ollama: {exc}\n"
                    "Check that Ollama is running and inspect System Status."
                )
            )
        except Exception as exc:
            self.task_manager.finish_task(task, status="failed")
            self.logger.error("Unexpected orchestrator error: %s", exc)
            return TurnResult(response_text=f"Internal error while handling request: {exc}")

    def handle_input_stream(
        self,
        user_text: str,
        session_id: str | None = None,
        store_user_message: bool = True,
    ) -> Iterator[dict[str, Any]]:
        """Yield structured SSE events ('meta', 'tool', 'confirmation', 'token', 'done', 'error')."""
        session = self.ensure_session(session_id)

        if not user_text.strip():
            yield {"type": "done", "content": "", "session_id": session.id}
            return

        yield {"type": "meta", "session_id": session.id}

        # Step 0: Resolve active pending confirmation directly (prevents repeated confirmation loops!)
        conf_res = self._try_resolve_pending_confirmation_text(
            session.id,
            user_text,
            store_user_message=store_user_message,
        )
        if conf_res is not None:
            yield from self._yield_turn_result_events(session.id, conf_res)
            return

        # Step 0b: Resolve active multi-turn clarification (music source / favourite playlist)
        clar_res = self._try_resolve_clarification_text(
            session.id,
            user_text,
            store_user_message=store_user_message,
        )
        if clar_res is not None:
            yield from self._yield_turn_result_events(session.id, clar_res)
            return

        task_ctx = self.memory.get_task_context(session.id)
        intent = self.intent_router.route(user_text, discussed_entities=task_ctx.discussed_entities)

        if intent.intent_type == IntentType.EMPTY:
            yield {"type": "done", "content": "", "session_id": session.id}
            return

        if intent.intent_type == IntentType.COMMAND:
            res = self._handle_command(intent.command or "", intent.command_args)
            yield {"type": "token", "delta": res.response_text}
            yield {"type": "done", "content": res.response_text, "session_id": session.id}
            return

        if intent.intent_type == IntentType.CLARIFICATION and intent.clarification_kind:
            if store_user_message:
                self.memory.add_message(session.id, "user", intent.raw_text)
            self._pending_clarifications[session.id] = {
                "kind": intent.clarification_kind,
                "originating_request": intent.raw_text,
            }
            self.memory.add_message(session.id, "assistant", intent.clarification_prompt, model_name="orchestrator")
            yield {"type": "token", "delta": intent.clarification_prompt}
            yield {"type": "done", "content": intent.clarification_prompt, "session_id": session.id}
            return

        if intent.intent_type == IntentType.TOOL_REQUEST and intent.tool_name:
            direct_call_id = f"tool_{uuid.uuid4().hex[:8]}"
            direct_label = self._human_tool_label(intent.tool_name, intent.tool_args)
            yield {
                "type": "tool_start",
                "id": direct_call_id,
                "tool": intent.tool_name,
                "label": direct_label,
                "arguments": intent.tool_args,
            }
            yield {"type": "status", "state": "running_tool", "detail": direct_label}
            res = self._run_direct_tool_turn(
                session.id,
                intent.raw_text,
                intent.tool_name,
                intent.tool_args,
                store_user_message=store_user_message,
                call_id=direct_call_id,
            )
            yield from self._yield_turn_result_events(session.id, res)
            return

        if not self.model_manager.is_ready:
            offline_msg = (
                "Local Ollama is not connected or no local model is selected. "
                "Start Ollama and refresh models in Settings."
            )
            yield {"type": "token", "delta": offline_msg}
            yield {"type": "done", "content": offline_msg, "session_id": session.id}
            return

        self._cancel_event.clear()
        try:
            task = self.task_manager.begin_task("llm_stream")
        except RuntimeError as exc:
            yield {"type": "error", "message": str(exc)}
            return

        started = time.perf_counter()
        tool_events: list[dict[str, Any]] = []
        accumulated = ""
        active_model_name = self.model_manager.active_model.name if self.model_manager.active_model else "ollama"

        try:
            if store_user_message:
                self.memory.add_message(session.id, "user", intent.raw_text)

            yield {"type": "status", "state": "thinking", "detail": "Thinking locally..."}
            built = self._build_grounded_context(
                session_id=session.id,
                user_text=intent.raw_text,
                include_current_user_message=not store_user_message,
            )
            messages = list(built.llm_messages)

            seen_calls: set[str] = set()
            for _step in range(_MAX_TOOL_LOOP_STEPS):
                step_buffer: list[str] = []
                # Buffer start of step to detect <tool_call> OR fenced ```json tool calls so raw JSON never streams
                detected_tool_prefix = False
                streamed_live = False

                for chunk in self.model_manager.chat_stream(
                    messages=messages,
                    cancel_event=self._cancel_event,
                ):
                    if self._cancel_event.is_set():
                        break
                    if chunk.model:
                        active_model_name = chunk.model
                    if chunk.delta:
                        step_buffer.append(chunk.delta)
                        joined_so_far = "".join(step_buffer)
                        if not streamed_live:
                            stripped = joined_so_far.lstrip()
                            looks_like_tool_start = (
                                stripped.startswith("<tool_call")
                                or stripped.startswith("```json")
                                or stripped.startswith("```\n{")
                                or stripped.startswith("```\r\n{")
                                or (stripped.startswith("{") and '"tool"' in stripped)
                            )
                            maybe_tool_prefix = (
                                "<tool_call".startswith(stripped)
                                or "```json".startswith(stripped.lower())
                                or stripped in ("<", "`", "``", "```", "{")
                            )
                            if looks_like_tool_start:
                                detected_tool_prefix = True
                            elif not detected_tool_prefix and not maybe_tool_prefix and len(stripped) >= 14:
                                if not (stripped.startswith("```") and len(stripped) < 40):
                                    streamed_live = True
                                    yield {"type": "token", "delta": joined_so_far}
                        else:
                            # Stop streaming tokens if model suddenly starts an inline <tool_call> or fenced JSON tool block
                            tail_check = "".join(step_buffer[-4:]).lower()
                            if "<tool_call" in tail_check or "```json" in tail_check or '{"tool"' in tail_check:
                                detected_tool_prefix = True
                            elif not detected_tool_prefix:
                                yield {"type": "token", "delta": chunk.delta}

                full_step_text = "".join(step_buffer).strip()

                if self._cancel_event.is_set():
                    accumulated = self._strip_tool_markup(full_step_text) or "(Generation stopped.)"
                    break

                parsed_calls = self._parse_tool_calls(full_step_text)
                if not parsed_calls:
                    clean_reply = self._strip_tool_markup(full_step_text)
                    if not streamed_live and clean_reply:
                        yield {"type": "token", "delta": clean_reply}
                    accumulated = clean_reply or "(The local model returned an empty response.)"
                    break

                # Loop guard across one or more tool calls emitted in this step
                step_calls: list[tuple[str, dict[str, Any]]] = []
                call_ids: list[str] = []
                loop_hit = False
                for tool_name, tool_args in parsed_calls:
                    call_sig = f"{tool_name}:{json.dumps(tool_args, sort_keys=True)}"
                    if call_sig in seen_calls:
                        loop_hit = True
                        break
                    seen_calls.add(call_sig)
                    step_calls.append((tool_name, tool_args))
                    call_ids.append(f"tool_{uuid.uuid4().hex[:8]}")

                if loop_hit or not step_calls:
                    accumulated = "Stopped repeating the same tool call to avoid an infinite loop."
                    yield {"type": "token", "delta": accumulated}
                    break

                first_label = self._human_tool_label(step_calls[0][0], step_calls[0][1])
                yield {"type": "status", "state": "running_tool", "detail": first_label}
                for call_id, (tool_name, tool_args) in zip(call_ids, step_calls):
                    yield {
                        "type": "tool_start",
                        "id": call_id,
                        "tool": tool_name,
                        "label": self._human_tool_label(tool_name, tool_args),
                        "arguments": tool_args,
                    }

                # Execute independent read-only calls concurrently via execute_batch; guarded calls run safely in order
                batch_results = self.mcp.execute_batch(step_calls, user_confirmed=False)

                confirmation_triggered = False
                result_blocks: list[str] = []
                for call_id, (tool_name, tool_args), tool_res in zip(call_ids, step_calls, batch_results):
                    if tool_res.requires_confirmation:
                        pending = self.create_pending_confirmation(
                            session_id=session.id,
                            tool_name=tool_name,
                            arguments=tool_args,
                            originating_request=intent.raw_text,
                        )
                        confirm_msg = self._build_confirmation_prompt_text(pending)
                        yield {
                            "type": "tool",
                            "id": call_id,
                            "tool": tool_name,
                            "label": self._human_tool_label(tool_name, tool_args),
                            "arguments": tool_args,
                            "success": True,
                            "pending": True,
                            "duration_ms": tool_res.duration_ms,
                            "summary": "Waiting for your confirmation",
                        }
                        yield {
                            "type": "confirmation",
                            "confirmation": pending.to_public_dict(),
                        }
                        yield {"type": "token", "delta": confirm_msg}
                        accumulated = confirm_msg
                        confirmation_triggered = True
                        break

                    self._record_tool_in_task_context(session.id, tool_name, tool_args, tool_res)
                    event_entry = {
                        "id": call_id,
                        "tool": tool_name,
                        "label": self._human_tool_label(tool_name, tool_args),
                        "arguments": tool_args,
                        "success": tool_res.success,
                        "duration_ms": tool_res.duration_ms,
                        "cached": tool_res.cached,
                        "summary": self._summarize_tool_result(tool_name, tool_res),
                    }
                    tool_events.append(event_entry)
                    yield {"type": "tool", **event_entry}

                    tool_payload = (
                        tool_res.output if tool_res.success else {"error": tool_res.error}
                    )
                    result_blocks.append(
                        f"TOOL RESULT for '{tool_name}' (success={tool_res.success}):\n"
                        f"{json.dumps(tool_payload, ensure_ascii=False)}"
                    )

                if confirmation_triggered:
                    break

                yield {"type": "status", "state": "thinking", "detail": "Synthesizing verified results..."}
                messages.append({"role": "assistant", "content": full_step_text})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "\n\n".join(result_blocks)
                            + "\nReply concisely in natural language using ONLY verified values above. "
                            "For actions (like music or apps), use one short sentence. Never output JSON, raw URIs/URLs, or filler like 'Confirmation received'."
                        ),
                    }
                )
            else:
                accumulated = "Reached the maximum tool execution step limit for a single request."
                yield {"type": "token", "delta": accumulated}

            latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
            self.memory.add_message(
                session.id,
                "assistant",
                accumulated,
                model_name=active_model_name,
                metadata={"tool_events": tool_events} if tool_events else None,
            )
            self._update_task_query_if_substantive(session.id, intent.raw_text)
            self.task_manager.finish_task(task, status="stopped" if self._cancel_event.is_set() else "completed")
            yield {
                "type": "done",
                "content": accumulated,
                "session_id": session.id,
                "model": active_model_name,
                "latency_ms": latency_ms,
                "stopped": self._cancel_event.is_set(),
                "tool_events": tool_events,
            }
        except LLMProviderError as exc:
            self.task_manager.finish_task(task, status="failed")
            self.logger.error("Streaming LLM error: %s", exc)
            yield {"type": "error", "message": f"Local Ollama error: {exc}"}
        except Exception as exc:
            self.task_manager.finish_task(task, status="failed")
            self.logger.error("Unexpected streaming error: %s", exc)
            yield {"type": "error", "message": f"Internal error: {exc}"}

    def regenerate_stream(self, session_id: str) -> Iterator[dict[str, Any]]:
        """Remove the last assistant reply and regenerate a fresh answer for the last user prompt."""
        session = self.ensure_session(session_id)
        self.memory.delete_last_assistant_message(session.id)
        recent = self.memory.get_recent_messages(session.id, limit=20)
        last_user = next((m for m in reversed(recent) if m.role == "user"), None)
        if last_user is None:
            yield {"type": "error", "message": "No previous user message found to regenerate."}
            return
        yield from self.handle_input_stream(
            user_text=last_user.content,
            session_id=session.id,
            store_user_message=False,
        )

    # ------------------------------------------------------------------
    # Internal Helpers: Memory Context, Tool Loop, & Formatting
    # ------------------------------------------------------------------

    def _build_grounded_context(
        self,
        session_id: str,
        user_text: str,
        include_current_user_message: bool = False,
    ):
        active_model = self.model_manager.active_model
        response_pref = str(
            self.user_settings.get("model", {}).get("response_preference", "balanced")
        )
        task_ctx = self.memory.get_task_context(session_id)
        base_prompt = build_system_prompt(
            active_model_name=active_model.name if active_model else None,
            available_tool_schemas=self.mcp.discover_tools(),
            response_preference=response_pref,
            user_text=user_text,
            active_entities=task_ctx.discussed_entities,
        )
        return self.context_builder.build(
            session_id=session_id,
            current_user_text=user_text,
            base_system_prompt=base_prompt,
            include_current_user_message=include_current_user_message,
        )

    def _run_llm_with_tools(
        self,
        session_id: str,
        user_text: str,
    ) -> tuple[str, str, float, list[dict[str, Any]], PendingConfirmation | None]:
        started = time.perf_counter()
        built = self._build_grounded_context(
            session_id=session_id,
            user_text=user_text,
            include_current_user_message=False,
        )
        messages = list(built.llm_messages)
        tool_events: list[dict[str, Any]] = []
        seen_calls: set[str] = set()
        last_model = self.model_manager.active_model.name if self.model_manager.active_model else "ollama"

        for _step in range(_MAX_TOOL_LOOP_STEPS):
            chat_resp = self.model_manager.chat(messages=messages)
            last_model = chat_resp.model
            reply_text = chat_resp.content or "(The local model returned an empty response.)"
            parsed_calls = self._parse_tool_calls(reply_text)
            if not parsed_calls:
                elapsed = round((time.perf_counter() - started) * 1000.0, 2)
                return reply_text, last_model, elapsed, tool_events, None

            step_calls: list[tuple[str, dict[str, Any]]] = []
            for tool_name, tool_args in parsed_calls:
                sig = f"{tool_name}:{json.dumps(tool_args, sort_keys=True)}"
                if sig in seen_calls:
                    elapsed = round((time.perf_counter() - started) * 1000.0, 2)
                    return (
                        "Stopped repeating the same tool call to prevent a loop.",
                        last_model,
                        elapsed,
                        tool_events,
                        None,
                    )
                seen_calls.add(sig)
                step_calls.append((tool_name, tool_args))

            batch_results = self.mcp.execute_batch(step_calls, user_confirmed=False)
            result_blocks: list[str] = []
            for (tool_name, tool_args), tool_res in zip(step_calls, batch_results):
                if tool_res.requires_confirmation:
                    pending = self.create_pending_confirmation(
                        session_id=session_id,
                        tool_name=tool_name,
                        arguments=tool_args,
                        originating_request=user_text,
                    )
                    elapsed = round((time.perf_counter() - started) * 1000.0, 2)
                    return (
                        self._build_confirmation_prompt_text(pending),
                        last_model,
                        elapsed,
                        tool_events,
                        pending,
                    )

                self._record_tool_in_task_context(session_id, tool_name, tool_args, tool_res)
                tool_events.append(
                    {
                        "tool": tool_name,
                        "arguments": tool_args,
                        "success": tool_res.success,
                        "duration_ms": tool_res.duration_ms,
                        "cached": tool_res.cached,
                    }
                )
                payload = tool_res.output if tool_res.success else {"error": tool_res.error}
                result_blocks.append(
                    f"TOOL RESULT for '{tool_name}' (success={tool_res.success}):\n"
                    f"{json.dumps(payload, ensure_ascii=False)}"
                )

            messages.append({"role": "assistant", "content": reply_text})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "\n\n".join(result_blocks)
                        + "\nNow answer the user accurately using ONLY verified values and sources from the result(s) above."
                    ),
                }
            )

        elapsed = round((time.perf_counter() - started) * 1000.0, 2)
        return (
            "Reached maximum tool execution steps for one turn.",
            last_model,
            elapsed,
            tool_events,
            None,
        )

    def _yield_turn_result_events(self, session_id: str, res: TurnResult) -> Iterator[dict[str, Any]]:
        if res.tool_events:
            for ev in res.tool_events:
                yield {"type": "tool", **ev}
        if res.pending_confirmation is not None:
            yield {
                "type": "confirmation",
                "confirmation": res.pending_confirmation.to_public_dict(),
            }
        yield {"type": "token", "delta": res.response_text}
        yield {
            "type": "done",
            "content": res.response_text,
            "session_id": session_id,
            "used_tool": res.used_tool,
        }

    def _run_direct_tool_turn(
        self,
        session_id: str,
        user_text: str,
        tool_name: str,
        tool_args: dict[str, Any],
        store_user_message: bool = True,
        call_id: str | None = None,
    ) -> TurnResult:
        cid = call_id or f"tool_{uuid.uuid4().hex[:8]}"
        label = self._human_tool_label(tool_name, tool_args)
        if store_user_message:
            self.memory.add_message(session_id, "user", user_text)

        # If favourite playlist is requested and not saved yet, clarify BEFORE prompting for permission
        if (
            tool_name == "spotify_control"
            and str(tool_args.get("action") or "").lower() == "play_favourite"
            and not str(tool_args.get("query") or "").strip()
            and not self._get_saved_favourite_playlist()
        ):
            self._pending_clarifications[session_id] = {
                "kind": "favourite_playlist",
                "originating_request": user_text,
            }
            msg = (
                "I don't know which playlist is your favourite yet. "
                "Which playlist name or Spotify playlist link should I remember?"
            )
            self.memory.add_message(session_id, "assistant", msg, model_name="orchestrator")
            return TurnResult(
                response_text=msg,
                tool_events=[
                    {
                        "id": cid,
                        "tool": tool_name,
                        "label": label,
                        "arguments": tool_args,
                        "success": True,
                        "duration_ms": 0.0,
                        "summary": "Needs playlist name",
                    }
                ],
            )

        # If opening Chrome without a profile and multiple profiles exist, ask WHICH profile BEFORE confirmation
        if (
            tool_name == "browser_open_chrome"
            and not str(tool_args.get("profile") or "").strip()
        ):
            profiles = self.mcp.browser_plugin.controller.discover_chrome_profiles()
            if len(profiles) > 1:
                choices = ", ".join(f"{i}. {p.label()}" for i, p in enumerate(profiles, start=1))
                self._pending_clarifications[session_id] = {
                    "kind": "chrome_profile",
                    "originating_request": user_text,
                    "profiles": [p.to_dict() for p in profiles],
                    "deferred_url": str(tool_args.get("url") or ""),
                    "deferred_search_query": str(tool_args.get("search_query") or ""),
                    "deferred_engine": str(tool_args.get("engine") or "fast"),
                }
                msg = f"Which Chrome profile would you like to open? {choices}"
                self.memory.add_message(session_id, "assistant", msg, model_name="orchestrator")
                return TurnResult(
                    response_text=msg,
                    used_tool=tool_name,
                    tool_events=[
                        {
                            "id": cid,
                            "tool": tool_name,
                            "label": label,
                            "arguments": tool_args,
                            "success": True,
                            "duration_ms": 0.0,
                            "summary": "Waiting for Chrome profile choice",
                        }
                    ],
                )

        tool_result = self.mcp.execute_tool(tool_name, tool_args, user_confirmed=False)
        if tool_result.requires_confirmation:
            pending = self.create_pending_confirmation(
                session_id=session_id,
                tool_name=tool_name,
                arguments=tool_args,
                originating_request=user_text,
            )
            msg = self._build_confirmation_prompt_text(pending)
            self.memory.add_message(session_id, "assistant", msg, model_name="mcp-tool")
            return TurnResult(
                response_text=msg,
                used_tool=tool_name,
                pending_confirmation=pending,
                tool_events=[
                    {
                        "id": cid,
                        "tool": tool_name,
                        "label": label,
                        "arguments": tool_args,
                        "success": True,
                        "pending": True,
                        "duration_ms": tool_result.duration_ms,
                        "summary": "Waiting for your confirmation",
                    }
                ],
            )

        self._record_tool_in_task_context(session_id, tool_name, tool_args, tool_result)

        if tool_result.success and tool_result.output.get("needs_clarification"):
            clar_entry: dict[str, Any] = {
                "kind": str(tool_result.output.get("clarification_kind") or "favourite_playlist"),
                "originating_request": user_text,
            }
            if tool_name == "browser_open_chrome":
                clar_entry.update(
                    {
                        "profiles": tool_result.output.get("profiles") or [],
                        "deferred_url": str(tool_result.output.get("deferred_url") or ""),
                        "deferred_search_query": str(tool_result.output.get("deferred_search_query") or ""),
                        "deferred_engine": str(tool_result.output.get("deferred_engine") or "fast"),
                    }
                )
            self._pending_clarifications[session_id] = clar_entry
            msg = str(tool_result.output.get("detail") or "Please provide more detail.")
            self.memory.add_message(session_id, "assistant", msg, model_name="mcp-tool")
            return TurnResult(
                response_text=msg,
                used_tool=tool_name,
                latency_ms=tool_result.duration_ms,
                tool_events=[
                    {
                        "id": cid,
                        "tool": tool_name,
                        "label": label,
                        "arguments": tool_args,
                        "success": True,
                        "duration_ms": tool_result.duration_ms,
                        "summary": "Needs clarification",
                    }
                ],
            )

        if tool_result.success:
            formatted = self._format_tool_output(tool_name, tool_result.output)
        else:
            formatted = f"Could not run {tool_name}: {tool_result.error}"

        self.memory.add_message(
            session_id,
            "assistant",
            formatted,
            model_name="mcp-tool",
        )
        return TurnResult(
            response_text=formatted,
            used_tool=tool_name,
            latency_ms=tool_result.duration_ms,
            tool_events=[
                {
                    "id": cid,
                    "tool": tool_name,
                    "label": label,
                    "arguments": tool_args,
                    "success": tool_result.success,
                    "duration_ms": tool_result.duration_ms,
                    "cached": tool_result.cached,
                    "summary": self._summarize_tool_result(tool_name, tool_result),
                }
            ],
        )

    def _record_tool_in_task_context(
        self,
        session_id: str,
        tool_name: str,
        tool_args: dict[str, Any],
        result: ToolExecutionResult,
    ) -> None:
        entities: dict[str, Any] = {}
        if result.success and tool_name in ("get_top_memory_processes", "get_top_processes"):
            procs = result.output.get("processes") or []
            if procs:
                top = procs[0]
                entities["top_process"] = {
                    "pid": top.get("pid"),
                    "name": top.get("name"),
                    "ram_mb": top.get("ram_mb"),
                    "cpu_percent": top.get("cpu_percent"),
                    "is_critical": top.get("is_critical", False),
                }
        elif result.success and tool_name == "inspect_process" and result.output.get("found"):
            proc = result.output.get("process") or {}
            entities["top_process"] = {
                "pid": proc.get("pid"),
                "name": proc.get("name"),
                "ram_mb": proc.get("ram_mb"),
                "is_critical": proc.get("is_critical", False),
            }
        elif tool_name == "open_application" and tool_args.get("app_name"):
            entities["last_application"] = str(tool_args["app_name"]).strip().lower()
        elif tool_name == "spotify_control":
            entities["music_source"] = "spotify"
            entities["last_application"] = "spotify"
            act = str(tool_args.get("action") or "").lower()
            query = str(tool_args.get("query") or "").strip()
            if act in ("play_playlist", "play_favourite") and query:
                entities["last_playlist"] = query
        elif tool_name.startswith("browser_") and result.success and isinstance(result.output, dict):
            entities["last_application"] = "chrome"
            if tool_name == "browser_open_chrome":
                entities["browser_active"] = bool(result.output.get("cdp_connected", result.output.get("ok")))
            elif result.output.get("ok"):
                entities["browser_active"] = True
            prof_info = result.output.get("profile")
            if isinstance(prof_info, dict) and prof_info.get("profile_dir"):
                entities["active_chrome_profile"] = prof_info.get("display_name") or prof_info.get("profile_dir")
            if result.output.get("url"):
                entities["active_browser_url"] = str(result.output["url"])
        elif tool_name in ("ai_chat_control", "web_app_control") and result.success and isinstance(result.output, dict):
            app_val = str(result.output.get("app") or tool_args.get("app") or "").strip().lower()
            if app_val:
                entities["active_web_app"] = app_val
                entities["last_application"] = app_val
            if result.output.get("ok"):
                entities["browser_active"] = True
            if result.output.get("url"):
                entities["active_browser_url"] = str(result.output["url"])
        elif tool_name == "desktop_window_control" and tool_args.get("app_name"):
            entities["last_application"] = str(tool_args["app_name"]).strip().lower()

        self.memory.update_task_context(
            session_id=session_id,
            last_tool_name=tool_name,
            last_tool_args=tool_args,
            last_tool_result=result.output if result.success else {"error": result.error},
            discussed_entities=entities if entities else None,
        )

    def _update_task_query_if_substantive(self, session_id: str, user_text: str) -> None:
        cleaned = user_text.strip()
        lower = cleaned.lower()
        meta_phrases = ("try again", "search again", "continue", "make it shorter", "close it")
        if len(cleaned) >= 4 and not any(p in lower for p in meta_phrases):
            self.memory.update_task_context(
                session_id=session_id,
                last_user_query=cleaned,
                last_topic=cleaned[:100],
            )

    @staticmethod
    def _strip_tool_markup(text: str) -> str:
        """Remove any accidental <tool_call> or fenced tool JSON blocks from user-facing output."""
        cleaned = _TOOL_CALL_TAG_RE.sub("", text or "")
        cleaned = _FENCED_TOOL_CALL_RE.sub("", cleaned)
        return cleaned.strip()

    @staticmethod
    def _human_tool_label(tool_name: str, tool_args: dict[str, Any]) -> str:
        """Build a concise ChatGPT-style activity label for live tool-use UI cards."""
        if tool_name == "spotify_control":
            act = str(tool_args.get("action") or "play").lower()
            query = str(tool_args.get("query") or "").strip()
            if act == "next":
                return "Skipping to next track on Spotify"
            if act == "previous":
                return "Returning to previous track on Spotify"
            if act in ("pause", "stop"):
                return "Pausing Spotify"
            if act in ("play", "resume"):
                return "Resuming Spotify playback"
            if act == "play_song" and query:
                return f"Playing '{query[:40]}' on Spotify"
            if act in ("play_playlist", "play_favourite"):
                return f"Playing playlist on Spotify" + (f" ({query[:32]})" if query and "://" not in query else "")
            if act in ("play_saved", "play_liked"):
                return "Playing Liked Songs on Spotify"
            if act in ("volume_set", "volume_up", "volume_down", "mute"):
                return "Adjusting Spotify volume"
            if act == "select_device":
                return f"Switching Spotify device to {tool_args.get('device', '')}".strip()
            return f"Controlling Spotify ({act})"
        if tool_name == "spotify_status":
            return "Checking Spotify playback"
        if tool_name == "spotify_devices":
            return "Listing Spotify devices"
        if tool_name == "web_search":
            q = str(tool_args.get("query") or "").strip()
            return f"Searching the web for '{q[:42]}'" if q else "Searching the web"
        if tool_name == "fetch_webpage":
            return "Reading webpage content"
        if tool_name in ("open_website", "browser_open_url"):
            return "Opening website in browser"
        if tool_name == "open_application":
            return f"Opening {tool_args.get('app_name', 'application')}"
        if tool_name == "get_local_time":
            return "Checking local time"
        if tool_name == "get_memory_usage":
            return "Checking system RAM"
        if tool_name == "get_cpu_usage":
            return "Checking CPU usage"
        if tool_name == "get_gpu_status":
            return "Checking GPU status"
        if tool_name in ("get_top_memory_processes", "get_top_processes"):
            return "Inspecting top processes"
        if tool_name == "stop_process":
            return f"Closing {tool_args.get('process_name') or 'process'}"
        if tool_name == "calculator":
            return f"Calculating {str(tool_args.get('expression') or '')[:32]}".strip()
        if tool_name == "get_weather":
            return f"Checking weather for {tool_args.get('location') or 'location'}"
        if tool_name == "get_world_news":
            return f"Fetching {tool_args.get('topic') or 'world'} news"
        if tool_name == "open_world_monitor":
            return "Opening World Monitor"
        if tool_name == "convert_units":
            return f"Converting {tool_args.get('from_unit', '')} to {tool_args.get('to_unit', '')}".strip()
        if tool_name == "manage_notes":
            return f"Notes ({tool_args.get('action') or 'list'})"
        if tool_name == "clipboard_tool":
            return "Reading clipboard" if str(tool_args.get("action") or "read").lower() == "read" else "Copying to clipboard"
        if tool_name == "ascii_draw":
            return f"Drawing ASCII {tool_args.get('mode') or 'diagram'}"
        if tool_name == "list_chrome_profiles":
            return "Listing Chrome profiles"
        if tool_name == "browser_open_chrome":
            prof = str(tool_args.get("profile") or "").strip()
            return f"Opening Chrome ({prof})" if prof else "Opening Chrome"
        if tool_name == "browser_list_tabs":
            return "Listing open Chrome tabs"
        if tool_name == "browser_new_tab":
            return "Opening new Chrome tab"
        if tool_name == "browser_switch_tab":
            return f"Switching Chrome tab to {tool_args.get('target', '')}".strip()
        if tool_name == "browser_close_tab":
            return "Closing Chrome tab"
        if tool_name == "browser_search":
            q = str(tool_args.get("query") or "").strip()
            return f"Searching Chrome for '{q[:40]}'" if q else "Searching in Chrome"
        if tool_name == "browser_read_page":
            return "Reading active Chrome tab DOM"
        if tool_name == "browser_click":
            return f"Clicking '{str(tool_args.get('target') or '')[:32]}' in Chrome"
        if tool_name == "browser_type":
            return "Typing into Chrome input"
        if tool_name == "browser_scroll":
            return f"Scrolling {tool_args.get('direction', 'down')} in Chrome"
        if tool_name == "ai_chat_control":
            app_lbl = str(tool_args.get("app") or "AI").title()
            act = str(tool_args.get("action") or "open").replace("_", " ")
            return f"{app_lbl}: {act}"
        if tool_name == "web_app_control":
            app_lbl = str(tool_args.get("app") or "Web app").title()
            act = str(tool_args.get("action") or "open").replace("_", " ")
            return f"{app_lbl}: {act}"
        if tool_name == "desktop_window_control":
            act = str(tool_args.get("action") or "focus").lower()
            if act == "list":
                return "Listing open desktop windows"
            return f"Switching to {tool_args.get('app_name') or 'window'}"
        return f"Using {tool_name.replace('_', ' ')}"

    @staticmethod
    def _summarize_tool_result(tool_name: str, result: ToolExecutionResult) -> str:
        if not result.success:
            return str(result.error or "Failed")[:120]
        out = result.output if isinstance(result.output, dict) else {}
        detail = str(out.get("detail") or "").strip()
        if detail:
            return detail[:140]
        if tool_name == "get_local_time":
            return str(out.get("time_12h") or out.get("local_time") or "Retrieved local time")
        if tool_name == "get_memory_usage" and out.get("percent") is not None:
            return f"{out.get('used_gb')} / {out.get('total_gb')} GB ({out.get('percent')}%)"
        if tool_name == "get_cpu_usage" and out.get("cpu_percent") is not None:
            return f"CPU {out.get('cpu_percent')}%"
        if tool_name == "web_search":
            return f"Found {len(out.get('results') or [])} result(s)"
        return "Completed"

    @staticmethod
    def _parse_tool_calls(text: str) -> list[tuple[str, dict[str, Any]]]:
        """Parse one or more structured <tool_call>{...}</tool_call> or fenced ```json tool blocks."""
        calls: list[tuple[str, dict[str, Any]]] = []
        for match in _TOOL_CALL_TAG_RE.finditer(text):
            try:
                payload = json.loads(match.group(1))
            except json.JSONDecodeError:
                continue
            if not isinstance(payload, dict):
                continue
            tool_name = str(payload.get("tool") or "").strip()
            arguments = payload.get("arguments")
            if tool_name and isinstance(arguments, dict):
                calls.append((tool_name, arguments))
        if calls:
            return calls

        # Fallback: catch accidental ```json {"tool": "...", "arguments": {...}} ``` emitted by small local LLMs
        for match in _FENCED_TOOL_CALL_RE.finditer(text):
            try:
                payload = json.loads(match.group(1))
            except json.JSONDecodeError:
                continue
            if not isinstance(payload, dict):
                continue
            tool_name = str(payload.get("tool") or "").strip()
            arguments = payload.get("arguments")
            if tool_name and isinstance(arguments, dict):
                calls.append((tool_name, arguments))
        return calls

    @classmethod
    def _parse_tool_call(cls, text: str) -> tuple[str, dict[str, Any]] | None:
        calls = cls._parse_tool_calls(text)
        return calls[0] if calls else None

    @staticmethod
    def _build_confirmation_prompt_text(pending: PendingAction) -> str:
        return witty_confirm_prompt(pending.summary, pending.warning, pending.risk_level)

    @staticmethod
    def _describe_guarded_action(tool_name: str, arguments: dict[str, Any]) -> str:
        if tool_name == "stop_process":
            name = arguments.get("process_name") or "process"
            pid = arguments.get("pid")
            mode = "force-terminate" if arguments.get("force") else "gracefully close"
            return f"Attempt to {mode} {name} (PID {pid})."
        if tool_name == "open_application":
            return f"Launch approved application '{arguments.get('app_name')}'."
        if tool_name == "spotify_control":
            act = str(arguments.get("action") or "play")
            query = str(arguments.get("query") or "").strip()
            if query:
                return f"Run Spotify action '{act}' for '{query}'."
            return f"Run Spotify action '{act}'."
        if tool_name == "media_control":
            return f"Send local media control '{arguments.get('action')}'."
        if tool_name in ("open_website", "browser_open_url"):
            return f"Open website {arguments.get('url')} in the default browser."
        if tool_name == "delete_file":
            return f"Permanently delete file '{arguments.get('path')}'."
        if tool_name == "rename_file":
            return f"Rename '{arguments.get('path')}' to '{arguments.get('new_name')}'."
        if tool_name == "move_file":
            return f"Move '{arguments.get('path')}' to '{arguments.get('destination_path')}'."
        if tool_name == "create_text_file":
            return f"Create text file '{arguments.get('path')}'."
        if tool_name == "open_world_monitor":
            return "Open the World Monitor dashboard in your default browser."
        if tool_name == "clipboard_tool":
            return "Copy the requested text to your system clipboard."
        if tool_name == "browser_open_chrome":
            prof = str(arguments.get("profile") or "").strip()
            return f"Open Chrome with profile '{prof}'" if prof else "Open Chrome with DOM control"
        if tool_name == "browser_new_tab":
            url = str(arguments.get("url") or "").strip()
            return f"Open a new tab to {url}" if url else "Open a new Chrome tab"
        if tool_name == "browser_switch_tab":
            return f"Switch to tab '{arguments.get('target')}'"
        if tool_name == "browser_close_tab":
            return f"Close tab '{arguments.get('target') or 'current'}'"
        if tool_name == "browser_search":
            where = "a new tab" if arguments.get("new_tab") else "Chrome"
            return f"Search for '{arguments.get('query')}' in {where}"
        if tool_name == "browser_click":
            return f"Click '{arguments.get('target')}' in Chrome"
        if tool_name == "browser_type":
            tgt = str(arguments.get("target") or "the active input").strip()
            return f"Type into '{tgt}' in Chrome"
        if tool_name == "browser_scroll":
            return f"Scroll {arguments.get('direction', 'down')} in Chrome"
        if tool_name == "ai_chat_control":
            app_lbl = str(arguments.get("app") or "AI").title()
            act = str(arguments.get("action") or "open").lower()
            if act == "new_chat":
                return f"Start a new {app_lbl} chat"
            if act == "open_chat":
                return f"Open '{arguments.get('chat_name')}' in {app_lbl}"
            if act == "send_prompt":
                return f"Send your prompt to {app_lbl}"
            return f"Open {app_lbl} in Chrome"
        if tool_name == "web_app_control":
            app_lbl = str(arguments.get("app") or "web app").title()
            act = str(arguments.get("action") or "open").lower()
            if act == "send_message":
                return f"Send message to '{arguments.get('target')}' on {app_lbl}"
            if act == "search":
                return f"Search {app_lbl} for '{arguments.get('query')}'"
            if act in ("play", "pause"):
                return f"{act.title()} {app_lbl}"
            if act == "open_video":
                return f"Open video '{arguments.get('target')}' on {app_lbl}"
            if act == "open_chat":
                return f"Open '{arguments.get('target')}' on {app_lbl}"
            return f"Open {app_lbl} in Chrome"
        if tool_name == "desktop_window_control":
            act = str(arguments.get("action") or "focus").lower()
            app_lbl = str(arguments.get("app_name") or "app")
            if act == "shortcut":
                return f"Run '{arguments.get('shortcut')}' in {app_lbl}"
            return f"Switch to {app_lbl}"
        return f"Execute guarded tool '{tool_name}' with arguments {arguments}."

    def _handle_voice_transcript(self, transcript: str) -> str:
        """Callback entry point for local voice pipelines."""
        result = self.handle_input(transcript)
        return result.response_text

    # ------------------------------------------------------------------
    # Slash Commands (Preserved for CLI & Chat Compatibility)
    # ------------------------------------------------------------------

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
        self.actions.register("/permissions", "List or clear remembered permissions (/permissions clear)", self._cmd_permissions)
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
        snap = self.get_live_status_snapshot()
        sys_info = snap["system"]
        mem = sys_info.get("memory", {})
        ram_text = (
            f"{mem['used_gb']} / {mem['total_gb']} GB ({mem['percent']}%)"
            if mem.get("total_gb")
            else "Unknown"
        )
        cpu_text = f"{sys_info['cpu_percent']}%" if sys_info.get("cpu_percent") is not None else "Unavailable"
        gpu = sys_info.get("gpu", {})
        gpu_text = (
            f"{gpu['name']} ({gpu['utilization_percent']}% | VRAM {gpu['vram_used_mb']}/{gpu['vram_total_mb']} MB)"
            if gpu.get("available")
            else "Not detected"
        )
        session_id = self.current_session.id if self.current_session else "none"
        sp_snap = snap.get("spotify", {})
        sp_label = (
            f"Connected ({sp_snap.get('account_name') or 'Spotify'}, {sp_snap.get('account_product') or 'unknown'})"
            if sp_snap.get("connected")
            else "Not connected (local Windows fallback active)"
        )
        lines = [
            "Jarvis System Status:",
            f"  Provider   : {self.llm_client.provider_name} ({'Connected' if snap['ollama']['connected'] else 'Offline'})",
            f"  Model      : {snap['model']['active'] or 'None'} (temp={snap['model']['temperature']})",
            f"  CPU        : {cpu_text} ({sys_info['cpu_count']} logical cores)",
            f"  RAM        : {ram_text}",
            f"  GPU        : {gpu_text}",
            f"  Voice      : {snap['voice']['summary']}",
            f"  Spotify    : {sp_label}",
            f"  MCP Tools  : {snap['mcp']['registered_tool_count']} registered",
            f"  Memory DB  : {snap['memory']['database_path']} (FTS5={'on' if snap['memory']['fts5_enabled'] else 'off'}, session={session_id})",
        ]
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
            f"  Speech speed   : {report['speech_speed']}x",
            f"  Audio backend  : {'sounddevice installed' if report['audio']['sounddevice_installed'] else 'sounddevice not installed'}",
            "  Components:",
        ]
        for comp in report["components"]:
            state = "READY" if comp["ready"] else ("ENABLED (NOT READY)" if comp["enabled"] else "DISABLED")
            lines.append(f"    - {comp['name']} [{comp['engine']}]: {state} — {comp['detail']}")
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
        messages = self.memory.get_recent_messages(self.current_session.id, limit=12)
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
        if tool_name == "get_local_time":
            return (
                f"Current local time: **{output.get('time_12h', output.get('local_time'))}** "
                f"on **{output.get('day_of_week')}, {output.get('date')}** "
                f"(`{output.get('local_time')}`)."
            )
        if tool_name == "get_memory_usage":
            if output.get("total_gb") is None:
                return "I could not read live system RAM telemetry on this host."
            return (
                f"**System RAM Usage** *(live local telemetry)*:\n"
                f"- Used: **{output['used_gb']} GB** / **{output['total_gb']} GB** (**{output['percent']}%**)\n"
                f"- Available: **{output['available_gb']} GB**"
            )
        if tool_name == "get_cpu_usage":
            cpu = output.get("cpu_percent")
            if cpu is None:
                return f"Logical CPU cores detected: **{output.get('logical_cores')}** (live CPU % unavailable)."
            return f"**CPU Usage** *(live local telemetry)*: **{cpu}%** across **{output.get('logical_cores')}** logical cores."
        if tool_name == "get_gpu_status":
            if not output.get("available"):
                return f"GPU telemetry unavailable: {output.get('detail', 'No supported GPU utility found.')}"
            return (
                f"**GPU Status** *(live nvidia-smi telemetry)*:\n"
                f"- GPU: **{output.get('name')}**\n"
                f"- Utilization: **{output.get('utilization_percent')}%**\n"
                f"- VRAM: **{output.get('vram_used_mb')} MB** / **{output.get('vram_total_mb')} MB** ({output.get('vram_percent')}%)\n"
                f"- Temperature: **{output.get('temperature_c')}°C**"
            )
        if tool_name in ("get_top_memory_processes", "get_top_processes"):
            procs = output.get("processes") or []
            if not procs:
                return "No running processes could be retrieved."
            sort_by = output.get("sort_by", "memory")
            lines = [f"**Top Processes by {sort_by.upper()}** *(live local system data)*:"]
            for idx, p in enumerate(procs, start=1):
                cpu_str = f"{p['cpu_percent']}% CPU" if p.get("cpu_percent") is not None else "CPU N/A"
                vram_str = f", {p['gpu_vram_mb']} MB VRAM" if p.get("gpu_vram_mb") else ""
                pub_str = f" · Publisher: {p['publisher']}" if p.get("publisher") else ""
                crit_str = " [Critical OS Process]" if p.get("is_critical") else ""
                lines.append(
                    f"{idx}. **{p['name']}** (PID `{p['pid']}`) — **{p['ram_mb']} MB RAM**, {cpu_str}{vram_str}{pub_str}{crit_str}"
                )
            lines.append("\nYou can ask me to inspect a PID or say \"Close it\" to request confirmation for closing the top non-critical application.")
            return "\n".join(lines)
        if tool_name == "open_application":
            app = output.get("app_name", "application")
            if output.get("opened"):
                target = output.get("target") or app
                return f"Launched **{app}** (`{target}`)."
            return f"Could not launch **{app}**: {output.get('detail', 'Application was not found.')}"
        if tool_name == "spotify_control":
            detail = str(output.get("detail") or "").strip()
            if detail:
                return detail
            return f"Spotify action `{output.get('action')}` completed."
        if tool_name == "spotify_status":
            if output.get("detail"):
                lines = [f"**Spotify Status**: {output['detail']}"]
                dev = output.get("device") or (
                    output.get("playback").get("device")
                    if isinstance(output.get("playback"), dict)
                    else None
                )
                if isinstance(dev, dict) and dev.get("name"):
                    vol = dev.get("volume_percent")
                    vol_str = f" · Volume {vol}%" if vol is not None else ""
                    lines.append(f"- Device: **{dev['name']}** ({dev.get('type', 'Device')}){vol_str}")
                return "\n".join(lines)
            return "Spotify playback status is currently unavailable."
        if tool_name == "spotify_devices":
            devices = output.get("devices") or []
            if not devices:
                return str(output.get("detail") or "No Spotify Connect playback devices are currently active.")
            lines = [f"**Available Spotify Devices ({len(devices)})**:"]
            for idx, d in enumerate(devices, start=1):
                active_tag = " **[Active]**" if d.get("is_active") else ""
                vol_str = f" · Vol {d['volume_percent']}%" if d.get("volume_percent") is not None else ""
                lines.append(f"{idx}. **{d.get('name')}** ({d.get('type', 'Device')}){active_tag}{vol_str}")
            return "\n".join(lines)
        if tool_name == "media_control":
            if output.get("executed"):
                return f"Executed media control `{output.get('action')}`."
            return f"Media control `{output.get('action')}` did not run: {output.get('detail', 'Unavailable on this OS.')}"
        if tool_name in ("open_website", "browser_open_url"):
            if output.get("opened"):
                method = output.get("method")
                via = f" ({method})" if method and method != "none" else ""
                return f"Opened `{output.get('url')}` in your default browser{via}."
            return f"Could not open `{output.get('url')}`: {output.get('detail', 'Browser launcher unavailable.')}"
        if tool_name == "web_search":
            if not output.get("available"):
                return f"**Web Search unavailable**: {output.get('detail', 'Online search is disabled or offline.')}"
            results = output.get("results") or []
            if not results:
                return f"**Web Search** (`{output.get('query')}`): {output.get('detail', 'No matching results found.')}"
            provider = output.get("provider", "online")
            lines = [f"**Web Search Results for \"{output.get('query')}\"** *(retrieved online via {provider})*:"]
            for idx, item in enumerate(results, start=1):
                title = item.get("title") or item.get("url") or "Result"
                url = item.get("url") or ""
                source = item.get("source") or ""
                snippet = item.get("snippet") or ""
                src_badge = f" — `{source}`" if source else ""
                lines.append(f"{idx}. [{title}]({url}){src_badge}")
                if snippet:
                    lines.append(f"   {snippet}")
            return "\n".join(lines)
        if tool_name == "fetch_webpage":
            if not output.get("fetched"):
                return f"**Webpage fetch failed** (`{output.get('url')}`): {output.get('detail', 'Unable to extract page content.')}"
            title = output.get("title") or output.get("final_url") or output.get("url")
            final_url = output.get("final_url") or output.get("url")
            excerpt = str(output.get("content") or "")[:1600]
            trunc_note = "\n\n*(Content truncated for readability.)*" if output.get("truncated") or len(str(output.get("content") or "")) > 1600 else ""
            return (
                f"**Extracted Webpage Content** *(retrieved online)*:\n"
                f"**{title}** — {final_url}\n\n{excerpt}{trunc_note}"
            )
        if tool_name in ("create_text_file", "rename_file", "move_file", "delete_file"):
            if output.get("created"):
                return f"Created `{output.get('path')}` ({output.get('bytes_written', 0)} bytes)."
            if output.get("renamed"):
                return f"Renamed `{output.get('old_path')}` to `{output.get('new_path')}`."
            if output.get("moved"):
                return f"Moved `{output.get('old_path')}` to `{output.get('new_path')}`."
            if output.get("deleted"):
                return f"Deleted `{output.get('path')}`."
        if tool_name == "list_chrome_profiles":
            profiles = output.get("profiles") or []
            if not profiles:
                return "No local Chrome profiles were found."
            lines = [f"**Chrome Profiles ({len(profiles)})**:"]
            for idx, p in enumerate(profiles, start=1):
                name = p.get("display_name") or p.get("profile_dir") or f"Profile {idx}"
                email = f" ({p['email']})" if p.get("email") else ""
                last_tag = " [Last Used]" if p.get("is_last_used") else ""
                lines.append(f"{idx}. **{name}**{email}{last_tag}")
            return "\n".join(lines)
        if tool_name == "browser_list_tabs":
            if not output.get("ok"):
                return str(output.get("detail") or "Chrome DOM control is not connected.")
            tabs = output.get("tabs") or []
            if not tabs:
                return "No open Chrome tabs were found."
            lines = [f"**Open Chrome Tabs ({len(tabs)})**:"]
            for idx, t in enumerate(tabs, start=1):
                active_tag = " **[Active]**" if t.get("active") else ""
                lines.append(f"{idx}. **{t.get('title') or 'Tab'}**{active_tag} — {t.get('url') or ''}")
            return "\n".join(lines)
        if tool_name == "browser_search":
            if not output.get("ok"):
                return str(output.get("detail") or "Browser search failed.")
            links = output.get("top_links") or []
            prefix = f"Opened Chrome ({output['opened_profile']}) and " if output.get("opened_profile") else ""
            header = f"{prefix}{output.get('detail') or 'Search complete.'}"
            if not links:
                return header
            lines = [header]
            for idx, item in enumerate(links[:6], start=1):
                lines.append(f"{idx}. [{item.get('text') or 'Link'}]({item.get('href') or ''}) `#{item.get('index')}`")
            lines.append("Tell me which link to click or ask about this page.")
            return "\n".join(lines)
        if tool_name == "browser_read_page":
            if not output.get("ok"):
                return str(output.get("detail") or "Could not read the active Chrome tab.")
            title = output.get("title") or "Current tab"
            url = output.get("url") or ""
            check_term = str(output.get("check_term") or "").strip()
            if check_term and output.get("found_on_page") is not None:
                if output.get("found_on_page"):
                    matches = output.get("matching_lines") or []
                    snippet = "\n".join(f"- {ln[:180]}" for ln in matches[:3])
                    return f"Yes, **{check_term}** appears on **{title}** ({url})." + (f"\n{snippet}" if snippet else "")
                return f"No, **{check_term}** was not found on **{title}** ({url})."
            headings = output.get("headings") or []
            raw_excerpt = output.get("focused_excerpt") if output.get("question") and output.get("focused_excerpt") else output.get("text")
            excerpt = str(raw_excerpt or "")[:1200]
            lines = [f"**{title}** — {url}"]
            if headings:
                lines.append("Headings: " + " · ".join(str(h) for h in headings[:5]))
            if excerpt:
                lines.append(excerpt)
            return "\n\n".join(lines)
        if tool_name == "ai_chat_control":
            if not output.get("ok"):
                return str(output.get("detail") or "AI chat action could not be completed.")
            act = str(output.get("action") or "").lower()
            if act == "list_chats":
                chats = output.get("chats") or []
                if not chats:
                    return str(output.get("detail") or "No sidebar chats found.")
                lines = [str(output.get("detail") or f"Found {len(chats)} chat(s):")]
                for idx, ch in enumerate(chats[:12], start=1):
                    lines.append(f"{idx}. **{ch.get('title') or 'Chat'}**")
                return "\n".join(lines)
            if act == "read_reply":
                reply_txt = str(output.get("reply") or "").strip()
                if reply_txt:
                    return f"**{str(output.get('app') or 'AI').title()} replied:**\n{reply_txt[:1500]}"
            detail = str(output.get("detail") or "").strip()
            if detail:
                return detail
        if tool_name == "web_app_control":
            if not output.get("ok"):
                return str(output.get("detail") or "Web app action could not be completed.")
            items = output.get("videos") or output.get("items") or output.get("messages") or []
            detail = str(output.get("detail") or "").strip()
            if items and isinstance(items, list):
                lines = [detail] if detail else []
                for idx, it in enumerate(items[:8], start=1):
                    if isinstance(it, dict):
                        lines.append(f"{idx}. **{it.get('title') or it.get('text') or 'Item'}**")
                    else:
                        lines.append(f"{idx}. {str(it)[:180]}")
                return "\n".join(lines)
            if detail:
                return detail
        if tool_name == "desktop_window_control":
            windows = output.get("windows")
            if isinstance(windows, list) and output.get("action") == "list":
                if not windows:
                    return str(output.get("detail") or "No open desktop windows detected.")
                lines = [f"**Open Windows ({len(windows)})**:"]
                for idx, w in enumerate(windows[:12], start=1):
                    lines.append(f"{idx}. **{w.get('title') or 'Window'}**")
                return "\n".join(lines)
            detail = str(output.get("detail") or "").strip()
            if detail:
                return detail
        if tool_name in ("browser_open_chrome", "browser_new_tab", "browser_switch_tab", "browser_close_tab", "browser_click", "browser_type", "browser_scroll"):
            if tool_name == "browser_open_chrome" and output.get("top_links"):
                links = output.get("top_links") or []
                lines = [f"Opened Chrome ({output.get('opened_profile') or 'selected profile'}) and searched for '{output.get('query')}'."]
                for idx, item in enumerate(links[:6], start=1):
                    lines.append(f"{idx}. [{item.get('text') or 'Link'}]({item.get('href') or ''}) `#{item.get('index')}`")
                return "\n".join(lines)
            detail = str(output.get("detail") or "").strip()
            if detail:
                return detail
        if tool_name == "ascii_draw":
            art = str(output.get("ascii_art") or "").rstrip()
            if art:
                return f"Here you go:\n```text\n{art}\n```"
        detail = str(output.get("detail") or "").strip()
        if detail:
            return detail
        return f"Completed {tool_name.replace('_', ' ')}."

    def _cmd_permissions(self, args: list[str]) -> str:
        if args and args[0].lower() == "clear":
            count = self.permission_store.clear_permissions()
            return f"Cleared {count} remembered permission(s)."
        perms = self.permission_store.list_permissions(include_revoked=False)
        if not perms:
            return "No remembered permissions are currently granted."
        lines = [f"Remembered Permissions ({len(perms)}):"]
        for p in perms:
            exp = p.expires_at or "No expiration"
            lines.append(f"  - [#{p.id}] {p.scope_label} ({p.risk_level.upper()} | tool={p.tool_name} | expires={exp})")
        return "\n".join(lines)

    def shutdown(self) -> None:
        self.logger.info("Shutting down Jarvis orchestrator.")
        self.stop_generation()
        self.voice.shutdown()
        self.mcp.shutdown()
        close_fn = getattr(self.llm_client.provider, "close", None)
        if callable(close_fn):
            close_fn()
        self.database.close()
