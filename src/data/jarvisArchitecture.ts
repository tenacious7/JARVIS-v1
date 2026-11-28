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
    title: 'Local HTTP/SSE Server & Dark Desktop GUI',
    modulePath: 'server/web_server.py · web/',
    phaseStatus: 'Implemented',
    summary:
      'Zero-dependency Python ThreadingHTTPServer bound strictly to localhost with Origin protection, SSE token streaming, Markdown/code copy UI, live System Status, Top Processes monitor, and Settings.',
  },
  {
    step: '03',
    title: 'Ollama Streaming & Dynamic Model Detection',
    modulePath: 'core/model_detector.py · ai/ollama_provider.py',
    phaseStatus: 'Upgraded',
    summary:
      'Dynamically detects installed Ollama models (zero auto-downloads), streams NDJSON tokens with cooperative Stop/Regenerate support, and exposes live temperature and model switching.',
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
    title: 'Three-Level Permissions, Confirmation State Machine & 26 MCP Tools',
    modulePath: 'security/ · core/confirmation_manager.py · agents/ · mcp/',
    phaseStatus: 'Phase 4 Upgraded',
    summary:
      '26 registered tools with unique pending action IDs (direct single-execution confirmation without LLM loops), SQLite-persisted narrow consent & GUI Permissions Manager, high-risk non-rememberable guards, Windows Spotify URI + GSMTC playback verification, and confined file operations.',
  },
  {
    step: '06',
    title: 'Local Voice System (Push-to-Talk, Piper & Wake Word)',
    modulePath: 'voice/ · config/voice.yaml',
    phaseStatus: 'Ready (Manual Model Setup)',
    summary:
      'Browser WAV & local mic push-to-talk via Whisper.cpp, Piper TTS that strips markdown and skips code blocks with immediate interruption, and optional off-by-default "Hey Jarvis" wake word.',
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
    name: 'sounddevice / piper-tts / openwakeword',
    scope: 'Optional Voice',
    purpose: 'Commented out in requirements.txt; never auto-installed. Voice mode reports honest setup instructions when absent.',
  },
];
