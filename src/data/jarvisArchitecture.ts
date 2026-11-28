export interface ReferenceRepoAudit {
  name: string;
  github: string;
  license: string;
  reusedArchitecture: string;
  excludedParts: string;
  integrationTarget: string;
}

export interface ArchitectureStage {
  step: string;
  title: string;
  modulePath: string;
  phaseStatus: string;
  summary: string;
}

export const REFERENCE_REPO_AUDITS: ReferenceRepoAudit[] = [
  {
    name: 'OpenJarvis',
    github: 'open-jarvis/openjarvis',
    license: 'Apache-2.0',
    reusedArchitecture:
      'Five-primitive separation: Intelligence (dynamic model catalog), Engine (BaseLLMProvider ABC supporting Ollama/llama.cpp/LM Studio), Agentic Orchestration, and local Tools & Memory.',
    excludedParts:
      'Optional cloud failovers (OpenAI, Anthropic, Google), Rust/Maturin native extension build chain, and heavy web frontend stack.',
    integrationTarget: 'core/orchestrator.py, core/model_detector.py, ai/llm_client.py',
  },
  {
    name: 'Friday — Tony Stark Demo',
    github: 'SAGAR-TAMANG/friday-tony-stark-demo',
    license: 'MIT',
    reusedArchitecture:
      'Strict separation between conversational/voice loop and Model Context Protocol (MCP) tool registration and execution.',
    excludedParts:
      'Gemini 2.5 Flash, OpenAI TTS, Sarvam STT, and LiveKit Cloud transport are excluded to keep Jarvis 100% offline.',
    integrationTarget: 'mcp/mcp_manager.py, mcp/tool_registry.py, mcp/tool_executor.py',
  },
  {
    name: 'Pipecat',
    github: 'pipecat-ai/pipecat',
    license: 'BSD-2-Clause',
    reusedArchitecture:
      'Modular frame-based streaming audio pipeline topology (Audio -> WakeWord -> STT -> Orchestrator -> TTS -> Audio) with future interruption support.',
    excludedParts:
      'Cloud WebRTC transports (Daily, LiveKit Cloud, Twilio) and cloud speech/LLM processors.',
    integrationTarget: 'voice/pipecat_pipeline.py, voice/voice_manager.py',
  },
  {
    name: 'Piper TTS',
    github: 'OHF-Voice/piper1-gpl',
    license: 'GPL-3.0-or-later',
    reusedArchitecture:
      'Offline neural ONNX text-to-speech synthesis interface with configurable local voice paths and isolated CLI subprocess boundary for GPL-3.0 compliance.',
    excludedParts:
      'Automatic voice weight downloads and mandatory install requirements during Phase 1 text mode.',
    integrationTarget: 'voice/text_to_speech.py, THIRD_PARTY_LICENSES.md',
  },
];

export const ARCHITECTURE_STAGES: ArchitectureStage[] = [
  {
    step: '01',
    title: 'Windows Launcher & Local Entry Point',
    modulePath: 'start.bat · main.py',
    phaseStatus: 'Preserved & Upgraded',
    summary:
      'Preserves your exact system-Python start.bat without auto-installing packages or models. main.py launches the local dark desktop Web GUI at 127.0.0.1:8765 by default (--cli and --check preserved).',
  },
  {
    step: '02',
    title: 'Local HTTP/SSE Server, Spotify OAuth Callback & Dark Desktop GUI',
    modulePath: 'server/web_server.py · web/',
    phaseStatus: 'Implemented',
    summary:
      'Zero-dependency Python ThreadingHTTPServer bound strictly to 127.0.0.1:8765 with Origin protection, SSE token streaming, official Spotify OAuth /callback + Settings connect/disconnect UI, continuous voice controls, live System Status, and Permissions Manager.',
  },
  {
    step: '03',
    title: 'Ollama Streaming & Dynamic Model Detection',
    modulePath: 'core/model_detector.py · ai/ollama_provider.py',
    phaseStatus: 'Upgraded',
    summary:
      'Dynamically detects installed Ollama models (zero auto-downloads), reuses persistent HTTP connection pools, streams NDJSON tokens with cooperative Stop/Regenerate support, and exposes live temperature and model switching.',
  },
  {
    step: '04',
    title: 'Real Conversational Memory & Context Engine',
    modulePath: 'memory/database.py · memory/context_builder.py',
    phaseStatus: 'Implemented',
    summary:
      'SQLite WAL + FTS5 full-text retrieval, rolling conversation summaries, conservative user-fact extraction, per-session active entity tracking, and reference resolution ("Try again", "Explain the second one", "Close it").',
  },
  {
    step: '05',
    title: 'Three-Level Permissions, Spotify Web API & 30 MCP Tools',
    modulePath: 'security/ · agents/desktop/spotify_web_api.py · agents/web/ · mcp/',
    phaseStatus: 'Phase 5 + Spotify OAuth',
    summary:
      '30 registered tools with concurrent read-only batch execution, short-TTL safe read cache, official Spotipy Spotify Web API OAuth & verified playback/device control (with automatic Windows GSMTC fallback), real multi-provider web_search + SSRF-hardened fetch_webpage, and SQLite-persisted narrow consent.',
  },
  {
    step: '06',
    title: 'Continuous Multi-Segment Voice & Streaming Piper TTS',
    modulePath: 'voice/recording_session.py · voice/streaming_tts.py',
    phaseStatus: 'Phase 5 Upgraded',
    summary:
      'Continuous Pause/Resume multi-segment voice capture (never auto-submits on silence) with VAD and incremental Whisper.cpp transcription, plus sentence-level streaming Piper TTS that starts speaking before the LLM finishes with instant interruption.',
  },
];

export const DEPENDENCY_LIST = [
  {
    name: 'Python Standard Library (3.11+)',
    scope: 'Core Runtime',
    purpose: 'Powers local ThreadingHTTPServer, SQLite + FTS5, urllib fallback, and Windows ctypes diagnostics.',
  },
  {
    name: 'PyYAML (>=6.0.1)',
    scope: 'Core (Existing)',
    purpose: 'Loads structured YAML configuration files from config/ (with stdlib fallback).',
  },
  {
    name: 'httpx (>=0.27.0)',
    scope: 'Core (Existing)',
    purpose: 'Local streaming HTTP client for Ollama at 127.0.0.1:11434 (with urllib streaming fallback).',
  },
  {
    name: 'psutil (>=5.9.0)',
    scope: 'Optional Recommended',
    purpose: 'Improves live per-process CPU, RAM, and executable path inspection on Windows (PowerShell fallback included).',
  },
  {
    name: 'spotipy (>=2.24.0,<3.0)',
    scope: 'Optional Spotify',
    purpose: 'Official Spotify Web API OAuth & verified playback/device control via existing 127.0.0.1:8765/callback (graceful Windows fallback when absent).',
  },
  {
    name: 'sounddevice / piper-tts / openwakeword',
    scope: 'Optional Voice',
    purpose: 'Commented out in requirements.txt; never auto-installed. Voice mode reports honest setup instructions when absent.',
  },
];
