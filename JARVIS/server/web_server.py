"""Lightweight localhost HTTP + SSE server connecting the Jarvis GUI to JarvisOrchestrator.

Built strictly on Python's standard library (`http.server.ThreadingHTTPServer`)
so zero heavyweight web frameworks or Electron runtimes are required.
Binds only to 127.0.0.1 and validates Origin on state-changing requests.
"""

from __future__ import annotations

import html
import json
import logging
import mimetypes
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from core.orchestrator import JarvisOrchestrator

_ALLOWED_LOCAL_ORIGINS = frozenset(
    {
        "http://127.0.0.1",
        "http://localhost",
    }
)


class JarvisHTTPServer(ThreadingHTTPServer):
    """Threaded localhost server holding a shared reference to JarvisOrchestrator."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        orchestrator: JarvisOrchestrator,
        web_dir: Path,
    ) -> None:
        self.orchestrator = orchestrator
        self.web_dir = web_dir.resolve()
        self.logger = logging.getLogger("jarvis.server")
        super().__init__(server_address, JarvisRequestHandler)


class JarvisRequestHandler(BaseHTTPRequestHandler):
    """Serves static GUI assets and JSON/SSE API endpoints strictly on localhost."""

    protocol_version = "HTTP/1.1"

    @property
    def orchestrator(self) -> JarvisOrchestrator:
        return self.server.orchestrator  # type: ignore[attr-defined]

    @property
    def web_dir(self) -> Path:
        return self.server.web_dir  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:
        # Route HTTP access logs to Jarvis's rotating file logger instead of noisy stderr
        self.server.logger.debug("%s - %s", self.address_string(), format % args)  # type: ignore[attr-defined]

    # ------------------------------------------------------------------
    # Security & Response Helpers
    # ------------------------------------------------------------------

    def _is_valid_local_origin(self) -> bool:
        """Prevent cross-origin pages from invoking local state-changing endpoints."""
        origin = self.headers.get("Origin")
        if not origin:
            return True
        parsed = urllib.parse.urlparse(origin)
        origin_base = f"{parsed.scheme}://{parsed.hostname}"
        return origin_base in _ALLOWED_LOCAL_ORIGINS

    def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    def _send_bytes(self, data: bytes, content_type: str, status: int = HTTPStatus.OK) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # Normal when the browser aborts an in-flight /api/voice/speak fetch (e.g. barge-in or stop)
            return

    def _send_html(self, html_body: str, status: int = HTTPStatus.OK) -> None:
        raw = html_body.encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    def _handle_spotify_oauth_callback(self, query: dict[str, list[str]]) -> None:
        """Handle official Spotify OAuth redirect on the existing JARVIS server (/callback)."""
        code = (query.get("code") or [""])[0]
        state = (query.get("state") or [""])[0]
        oauth_error = (query.get("error") or [""])[0] or None

        ok, status_payload, err_msg = self.orchestrator.spotify_web_api.complete_auth(
            code=code,
            state=state,
            error=oauth_error,
        )

        if ok:
            acct = str(status_payload.get("account_name") or "Spotify")
            prod = str(status_payload.get("account_product") or "unknown").title()
            heading = "Spotify Connected"
            message = f"Connected to Spotify as {acct} ({prod}). You can close this window and return to JARVIS."
        else:
            heading = "Spotify Connection Failed"
            message = err_msg or "Spotify authorization did not complete."

        # Safe JSON payload for window.opener.postMessage (strictly zero tokens/secrets)
        msg_payload = json.dumps(
            {
                "type": "SPOTIFY_OAUTH_RESULT",
                "ok": ok,
                "message": message,
            },
            ensure_ascii=False,
        ).replace("<", "\\u003c")

        safe_heading = html.escape(heading)
        safe_message = html.escape(message)
        badge_color = "#10b981" if ok else "#ef4444"

        page = (
            "<!DOCTYPE html><html lang='en'><head><meta charset='UTF-8' />"
            "<meta name='viewport' content='width=device-width, initial-scale=1.0' />"
            f"<title>{safe_heading} — JARVIS</title>"
            "<style>"
            "body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;"
            "background:#0b0f17;color:#e5e7eb;font-family:system-ui,-apple-system,Segoe UI,sans-serif;}"
            ".card{max-width:440px;padding:28px;border-radius:14px;background:#111827;"
            "border:1px solid #1f2937;text-align:center;box-shadow:0 16px 40px rgba(0,0,0,.45);}"
            f".dot{{width:12px;height:12px;border-radius:50%;background:{badge_color};margin:0 auto 14px;}}"
            "h1{margin:0 0 10px;font-size:1.2rem;font-weight:600;}"
            "p{margin:0 0 18px;font-size:.92rem;line-height:1.5;color:#9ca3af;}"
            "a{display:inline-block;padding:8px 16px;border-radius:8px;background:#1f2937;"
            "color:#f3f4f6;text-decoration:none;font-size:.88rem;border:1px solid #374151;}"
            "a:hover{background:#374151;}"
            "</style></head><body><div class='card'>"
            "<div class='dot'></div>"
            f"<h1>{safe_heading}</h1>"
            f"<p>{safe_message}</p>"
            "<a href='/'>Return to JARVIS</a>"
            "</div><script>"
            f"const payload = {msg_payload};"
            "try {"
            "  if (window.opener && !window.opener.closed) {"
            "    window.opener.postMessage(payload, window.location.origin);"
            "    setTimeout(() => window.close(), 600);"
            "  }"
            "} catch (_) {}"
            "</script></body></html>"
        )
        self._send_html(page, status=HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST)

    def _read_body_bytes(self, max_bytes: int = 12 * 1024 * 1024) -> bytes:
        raw_len = self.headers.get("Content-Length")
        if not raw_len:
            return b""
        try:
            length = int(raw_len)
        except ValueError:
            raise ValueError("Invalid Content-Length header.")
        if length < 0 or length > max_bytes:
            raise ValueError(f"Request body exceeds limit ({max_bytes} bytes).")
        return self.rfile.read(length) if length > 0 else b""

    def _read_json_body(self) -> dict[str, Any]:
        raw = self._read_body_bytes(max_bytes=2 * 1024 * 1024)
        if not raw:
            return {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Malformed JSON body: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError("JSON body must be an object.")
        return parsed

    def _serve_static(self, url_path: str) -> None:
        rel = url_path.lstrip("/") or "index.html"
        target = (self.web_dir / rel).resolve()
        try:
            target.relative_to(self.web_dir)
        except ValueError:
            self._send_json({"error": "Forbidden path."}, status=HTTPStatus.FORBIDDEN)
            return

        if not target.exists() or not target.is_file():
            self._send_json({"error": "Not found."}, status=HTTPStatus.NOT_FOUND)
            return

        mime, _ = mimetypes.guess_type(str(target))
        content_type = mime or "application/octet-stream"
        if content_type.startswith("text/") or content_type in ("application/javascript", "application/json"):
            content_type = f"{content_type}; charset=utf-8"

        self._send_bytes(target.read_bytes(), content_type=content_type)

    def _stream_sse(self, events_iter: Any) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()

        try:
            for event in events_iter:
                line = f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode("utf-8")
                self.wfile.write(line)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.orchestrator.stop_generation()

    # ------------------------------------------------------------------
    # HTTP Verb Routing
    # ------------------------------------------------------------------

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        try:
            if path in ("/callback", "/callback/"):
                self._handle_spotify_oauth_callback(query)
                return

            if path == "/api/health":
                self._send_json({"status": "ok", "app": "Jarvis"})
                return

            if path == "/api/status":
                self._send_json(self.orchestrator.get_live_status_snapshot())
                return

            if path == "/api/spotify/status":
                self._send_json(self.orchestrator.spotify_web_api.get_status(include_devices=True))
                return

            if path == "/api/spotify/auth-url":
                ok, url, err = self.orchestrator.spotify_web_api.begin_auth()
                self._send_json(
                    {"ok": ok, "url": url if ok else "", "error": None if ok else err},
                    status=HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST,
                )
                return

            if path == "/api/spotify/devices":
                dev_res = self.orchestrator.spotify_web_api.list_devices()
                self._send_json(dev_res, status=HTTPStatus.OK if dev_res.get("ok") else HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/processes":
                sort_by = (query.get("sort") or ["memory"])[0]
                limit = int((query.get("limit") or ["10"])[0])
                res = self.orchestrator.mcp.execute_tool(
                    "get_top_processes",
                    {"sort_by": sort_by, "limit": limit},
                )
                self._send_json(res.output if res.success else {"error": res.error, "processes": []})
                return

            if path == "/api/conversations":
                sessions = self.orchestrator.memory.list_sessions(limit=100)
                self._send_json(
                    {
                        "conversations": [self._serialize_session(s) for s in sessions],
                        "active_session_id": self.orchestrator.current_session.id
                        if self.orchestrator.current_session
                        else None,
                    }
                )
                return

            if path == "/api/conversations/search":
                q = (query.get("q") or [""])[0]
                sessions = self.orchestrator.memory.search_sessions(q, limit=50)
                self._send_json({"conversations": [self._serialize_session(s) for s in sessions]})
                return

            if path.startswith("/api/conversations/"):
                sid = path[len("/api/conversations/") :].strip("/")
                if "/" not in sid and sid:
                    session = self.orchestrator.memory.get_session(sid)
                    if session is None:
                        self._send_json({"error": "Conversation not found."}, status=HTTPStatus.NOT_FOUND)
                        return
                    self.orchestrator.current_session = session
                    msgs = self.orchestrator.memory.get_all_messages(sid)
                    self._send_json(
                        {
                            "conversation": self._serialize_session(session),
                            "messages": [
                                {
                                    "id": m.id,
                                    "role": m.role,
                                    "content": m.content,
                                    "model_name": m.model_name,
                                    "created_at": m.created_at,
                                    "metadata": m.metadata,
                                }
                                for m in msgs
                            ],
                        }
                    )
                    return

            if path == "/api/settings":
                self._send_json(
                    {
                        "settings": self.orchestrator.user_settings,
                        "active_model": self.orchestrator.model_manager.active_model.name
                        if self.orchestrator.model_manager.active_model
                        else None,
                    }
                )
                return

            if path == "/api/memory":
                facts = self.orchestrator.memory.list_facts(limit=100)
                self._send_json(
                    {
                        "fts5_enabled": self.orchestrator.database.fts5_enabled,
                        "facts": [
                            {
                                "id": f.id,
                                "key": f.fact_key,
                                "value": f.fact_value,
                                "category": f.category,
                                "updated_at": f.updated_at,
                            }
                            for f in facts
                        ],
                    }
                )
                return

            if path == "/api/voice/status":
                self._send_json(self.orchestrator.voice.detailed_report())
                return

            if path == "/api/permissions":
                self._send_json(self.orchestrator.list_granted_permissions_snapshot())
                return

            if path == "/api/tools":
                self._send_json({"tools": self.orchestrator.mcp.discover_tools()})
                return

            if path.startswith("/api/"):
                self._send_json({"error": "Unknown API endpoint."}, status=HTTPStatus.NOT_FOUND)
                return

            self._serve_static(path)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        if not self._is_valid_local_origin():
            self._send_json({"error": "Cross-origin requests are not permitted."}, status=HTTPStatus.FORBIDDEN)
            return

        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            if path == "/api/conversations":
                body = self._read_json_body()
                title = str(body.get("title") or "New Conversation")
                model_name = (
                    self.orchestrator.model_manager.active_model.name
                    if self.orchestrator.model_manager.active_model
                    else None
                )
                created = self.orchestrator.memory.create_session(title=title, model_name=model_name)
                self.orchestrator.current_session = created
                self._send_json({"conversation": self._serialize_session(created)}, status=HTTPStatus.CREATED)
                return

            if path.startswith("/api/conversations/") and path.endswith("/clear"):
                sid = path[len("/api/conversations/") : -len("/clear")].strip("/")
                removed = self.orchestrator.memory.clear_session_messages(sid)
                self._send_json({"cleared": removed, "session_id": sid})
                return

            if path == "/api/chat/stream":
                body = self._read_json_body()
                message = str(body.get("message") or "").strip()
                session_id = body.get("session_id")
                if not message:
                    self._send_json({"error": "Message cannot be empty."}, status=HTTPStatus.BAD_REQUEST)
                    return
                events = self.orchestrator.handle_input_stream(
                    user_text=message,
                    session_id=str(session_id) if session_id else None,
                )
                self._stream_sse(events)
                return

            if path == "/api/chat/stop":
                self.orchestrator.stop_generation()
                self._send_json({"stopped": True})
                return

            if path == "/api/chat/regenerate":
                body = self._read_json_body()
                session_id = str(body.get("session_id") or "")
                if not session_id:
                    self._send_json({"error": "session_id is required."}, status=HTTPStatus.BAD_REQUEST)
                    return
                events = self.orchestrator.regenerate_stream(session_id=session_id)
                self._stream_sse(events)
                return

            if path.startswith("/api/confirmations/"):
                cid = path[len("/api/confirmations/") :].strip("/")
                body = self._read_json_body()
                approved = bool(body.get("approved", False))
                remember_arg = body.get("remember", None)
                remember = bool(remember_arg) if remember_arg is not None else None
                result = self.orchestrator.resolve_confirmation(cid, approved=approved, remember=remember)
                payload: dict[str, Any] = {
                    "response": result.response_text,
                    "used_tool": result.used_tool,
                }
                if result.pending_confirmation is not None:
                    payload["confirmation"] = result.pending_confirmation.to_public_dict()
                self._send_json(payload)
                return

            if path == "/api/models/refresh":
                detection = self.orchestrator.model_manager.detect_and_select()
                self._send_json(
                    {
                        "connected": detection.service_running,
                        "active_model": detection.selected_model.name if detection.selected_model else None,
                        "models": [
                            {"name": m.name, "size_gb": m.size_gb, "parameter_size": m.parameter_size}
                            for m in detection.available_models
                        ],
                        "error": detection.error_message,
                    }
                )
                return

            if path == "/api/voice/session/start":
                sess = self.orchestrator.voice.recording_sessions.start_session()
                self._send_json(
                    {
                        "ok": True,
                        "session_id": sess.session_id,
                        "state": sess.state,
                    },
                    status=HTTPStatus.CREATED,
                )
                return

            if path.startswith("/api/voice/session/"):
                parts = [p for p in path[len("/api/voice/session/") :].split("/") if p]
                if len(parts) == 2:
                    vs_id, action = parts[0], parts[1]
                    mgr = self.orchestrator.voice.recording_sessions
                    if action == "segment":
                        wav_bytes = self._read_body_bytes(max_bytes=12 * 1024 * 1024)
                        raw_idx = self.headers.get("X-Segment-Index")
                        seg_idx = int(raw_idx) if (raw_idx is not None and raw_idx.lstrip("-").isdigit()) else None
                        ok, payload, err = mgr.append_segment(
                            session_id=vs_id,
                            wav_bytes=wav_bytes,
                            segment_index=seg_idx,
                            transcribe_incrementally=True,
                        )
                        self._send_json(
                            {"ok": ok, **payload, "error": err},
                            status=HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST,
                        )
                        return
                    if action == "pause":
                        ok, payload, err = mgr.pause_session(vs_id)
                        self._send_json(
                            {"ok": ok, **payload, "error": err},
                            status=HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST,
                        )
                        return
                    if action == "resume":
                        ok, payload, err = mgr.resume_session(vs_id)
                        self._send_json(
                            {"ok": ok, **payload, "error": err},
                            status=HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST,
                        )
                        return
                    if action == "finalize":
                        ok, payload, err = mgr.finalize_session(vs_id)
                        self._send_json(
                            {"ok": ok, **payload, "error": err},
                            status=HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST,
                        )
                        return
                    if action == "cancel":
                        ok, msg = mgr.cancel_session(vs_id)
                        self._send_json(
                            {"ok": ok, "message": msg},
                            status=HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST,
                        )
                        return

            if path == "/api/voice/warmup":
                ok, detail = self.orchestrator.voice.tts.warmup()
                self._send_json({"ok": ok, "detail": detail})
                return

            if path == "/api/voice/transcribe":
                content_type = (self.headers.get("Content-Type") or "").lower()
                if "audio/wav" in content_type or "application/octet-stream" in content_type:
                    wav_bytes = self._read_body_bytes(max_bytes=12 * 1024 * 1024)
                    ok, text_or_err = self.orchestrator.voice.transcribe_wav_bytes(wav_bytes)
                else:
                    body = self._read_json_body()
                    duration = float(body.get("duration_seconds", 5.0))
                    ok, text_or_err = self.orchestrator.voice.push_to_talk_local_mic(duration_seconds=duration)
                status = HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST
                self._send_json({"ok": ok, "text": text_or_err if ok else "", "error": None if ok else text_or_err}, status=status)
                return

            if path == "/api/voice/speak":
                body = self._read_json_body()
                text = str(body.get("text") or "").strip()
                play_locally = bool(body.get("play_locally", False))
                if not play_locally:
                    ok, wav_bytes, detail = self.orchestrator.voice.synthesize_sentence_bytes(text)
                    if not ok or not wav_bytes:
                        self._send_json({"ok": False, "error": detail}, status=HTTPStatus.BAD_REQUEST)
                        return
                    self._send_bytes(wav_bytes, content_type="audio/wav")
                    return
                ok, wav_path, detail = self.orchestrator.voice.synthesize_response(
                    text=text,
                    play_locally=True,
                )
                if not ok or wav_path is None:
                    self._send_json({"ok": False, "error": detail}, status=HTTPStatus.BAD_REQUEST)
                    return
                self._send_json({"ok": True, "detail": detail})
                return

            if path == "/api/voice/stop":
                self.orchestrator.voice.stop_speaking()
                self._send_json({"stopped": True})
                return

            if path == "/api/voice/listening":
                body = self._read_json_body()
                enable = bool(body.get("enabled", False))
                if enable:
                    ok, msg = self.orchestrator.voice.start_continuous_listening()
                    self._send_json({"ok": ok, "listening": ok, "message": msg}, status=HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST)
                else:
                    self.orchestrator.voice.stop_continuous_listening()
                    self._send_json({"ok": True, "listening": False, "message": "Continuous listening stopped."})
                return

            if path == "/api/spotify/disconnect":
                status_payload = self.orchestrator.spotify_web_api.disconnect()
                self._send_json({"ok": True, "status": status_payload})
                return

            if path == "/api/tools/request-stop-process":
                body = self._read_json_body()
                pid = int(body.get("pid", 0))
                name = str(body.get("process_name") or "")
                session = self.orchestrator.ensure_session(body.get("session_id"))
                pending = self.orchestrator.create_pending_confirmation(
                    session_id=session.id,
                    tool_name="stop_process",
                    arguments={"pid": pid, "process_name": name, "force": False},
                    originating_request=f"Stop process {name} (PID {pid}) from System Status",
                )
                self._send_json({"confirmation": pending.to_public_dict()})
                return

            self._send_json({"error": "Unknown API endpoint."}, status=HTTPStatus.NOT_FOUND)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_PATCH(self) -> None:
        if not self._is_valid_local_origin():
            self._send_json({"error": "Cross-origin requests are not permitted."}, status=HTTPStatus.FORBIDDEN)
            return

        path = urllib.parse.urlparse(self.path).path
        try:
            if path.startswith("/api/conversations/"):
                sid = path[len("/api/conversations/") :].strip("/")
                body = self._read_json_body()
                title = str(body.get("title") or "").strip()
                if not title:
                    self._send_json({"error": "Title cannot be empty."}, status=HTTPStatus.BAD_REQUEST)
                    return
                ok = self.orchestrator.memory.rename_session(sid, title)
                if not ok:
                    self._send_json({"error": "Conversation not found."}, status=HTTPStatus.NOT_FOUND)
                    return
                updated = self.orchestrator.memory.get_session(sid)
                self._send_json({"conversation": self._serialize_session(updated) if updated else None})
                return

            self._send_json({"error": "Unknown API endpoint."}, status=HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)

    def do_PUT(self) -> None:
        if not self._is_valid_local_origin():
            self._send_json({"error": "Cross-origin requests are not permitted."}, status=HTTPStatus.FORBIDDEN)
            return

        path = urllib.parse.urlparse(self.path).path
        try:
            if path == "/api/settings":
                body = self._read_json_body()
                saved = self.orchestrator.update_user_settings(body)
                self._send_json(
                    {
                        "settings": saved,
                        "active_model": self.orchestrator.model_manager.active_model.name
                        if self.orchestrator.model_manager.active_model
                        else None,
                    }
                )
                return

            self._send_json({"error": "Unknown API endpoint."}, status=HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)

    def do_DELETE(self) -> None:
        if not self._is_valid_local_origin():
            self._send_json({"error": "Cross-origin requests are not permitted."}, status=HTTPStatus.FORBIDDEN)
            return

        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/api/conversations/"):
            sid = path[len("/api/conversations/") :].strip("/")
            deleted = self.orchestrator.memory.delete_session(sid)
            if self.orchestrator.current_session and self.orchestrator.current_session.id == sid:
                remaining = self.orchestrator.memory.list_sessions(limit=1)
                self.orchestrator.current_session = remaining[0] if remaining else None
            self._send_json({"deleted": deleted, "session_id": sid})
            return

        if path.startswith("/api/memory/facts/"):
            raw_id = path[len("/api/memory/facts/") :].strip("/")
            if not raw_id.isdigit():
                self._send_json({"error": "Invalid fact ID."}, status=HTTPStatus.BAD_REQUEST)
                return
            deleted = self.orchestrator.memory.delete_fact(int(raw_id))
            self._send_json({"deleted": deleted, "id": int(raw_id)})
            return

        if path == "/api/permissions":
            cleared = self.orchestrator.permission_store.clear_permissions()
            self._send_json({"cleared": cleared})
            return

        if path.startswith("/api/permissions/"):
            raw_id = path[len("/api/permissions/") :].strip("/")
            if not raw_id.isdigit():
                self._send_json({"error": "Invalid permission ID."}, status=HTTPStatus.BAD_REQUEST)
                return
            revoked = self.orchestrator.permission_store.revoke_permission(int(raw_id))
            self._send_json({"revoked": revoked, "id": int(raw_id)})
            return

        self._send_json({"error": "Unknown API endpoint."}, status=HTTPStatus.NOT_FOUND)

    @staticmethod
    def _serialize_session(session: Any) -> dict[str, Any]:
        return {
            "id": session.id,
            "title": session.title,
            "model_name": session.model_name,
            "created_at": session.created_at,
            "updated_at": session.updated_at,
            "message_count": session.message_count,
            "summary": session.summary,
        }


def start_web_server(
    orchestrator: JarvisOrchestrator,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> tuple[JarvisHTTPServer, int]:
    """Start the local HTTP server, automatically falling back to an ephemeral port if busy."""
    web_dir = orchestrator.project_root / "web"
    try:
        server = JarvisHTTPServer((host, port), orchestrator=orchestrator, web_dir=web_dir)
    except OSError:
        server = JarvisHTTPServer((host, 0), orchestrator=orchestrator, web_dir=web_dir)
    actual_port = int(server.server_address[1])
    return server, actual_port


def run_server_in_background(
    orchestrator: JarvisOrchestrator,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> tuple[JarvisHTTPServer, int, threading.Thread]:
    """Start the HTTP server in a background daemon thread (useful for tests & embedding)."""
    server, actual_port = start_web_server(orchestrator=orchestrator, host=host, port=port)
    thread = threading.Thread(target=server.serve_forever, name="jarvis-http-server", daemon=True)
    thread.start()
    return server, actual_port, thread
