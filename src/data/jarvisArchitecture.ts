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
    title: 'Windows Launcher & Entry Point',
    modulePath: 'start.bat · main.py',
    phaseStatus: 'Implemented in Phase 1',
    summary:
      'Verifies Python and config files, activates .venv (or offers safe first-run setup without downloading AI models), and launches the interactive terminal UI.',
  },
  {
    step: '02',
    title: 'Local Ollama & Qwen Auto-Detection',
    modulePath: 'core/model_detector.py · ai/ollama_provider.py',
    phaseStatus: 'Implemented in Phase 1',
    summary:
      'Checks Ollama CLI and HTTP service dynamically, reads installed models with zero hardcoded names, and applies priority: Previous -> Qwen (smallest footprint first) -> Fallback.',
  },
  {
    step: '03',
    title: 'Central Jarvis Orchestrator',
    modulePath: 'core/orchestrator.py · core/task_manager.py',
    phaseStatus: 'Implemented in Phase 1',
    summary:
      'Single unified controller enforcing a single-active-LLM-session guard (6 GB RAM / 4 GB VRAM safety), intent routing, event dispatching, and startup timing.',
  },
  {
    step: '04',
    title: 'MCP Tools & Default-Deny Security',
    modulePath: 'mcp/ · security/',
    phaseStatus: 'Implemented in Phase 1',
    summary:
      'Separates tool execution from LLM output, validates argument schemas and shell-injection patterns, blocks arbitrary shell commands, and ships 3 read-only diagnostic tools.',
  },
  {
    step: '05',
    title: 'Local SQLite Conversation Memory',
    modulePath: 'memory/database.py · memory/conversation_memory.py',
    phaseStatus: 'Implemented in Phase 1',
    summary:
      'Persists sessions, UTC timestamps, and message turns locally in data/jarvis.db (WAL mode) with keyword retrieval ready for future semantic expansion.',
  },
  {
    step: '06',
    title: 'Optional Local Voice Interfaces',
    modulePath: 'voice/ · config/voice.yaml',
    phaseStatus: 'Interfaces Ready (Optional)',
    summary:
      'Lazy-loaded adapters for Pipecat (local_audio), Whisper.cpp, Piper TTS, and openWakeWord ("Hey Jarvis"). Missing dependencies never crash text mode.',
  },
];

export const DEPENDENCY_LIST = [
  {
    name: 'PyYAML (>=6.0.1)',
    scope: 'Core (Phase 1)',
    purpose: 'Loads structured YAML configuration files from config/ (with stdlib fallback).',
  },
  {
    name: 'httpx (>=0.27.0)',
    scope: 'Core (Phase 1)',
    purpose: 'Local HTTP client communicating with Ollama at 127.0.0.1:11434 (with urllib fallback).',
  },
  {
    name: 'pytest (>=8.0.0)',
    scope: 'Dev & Testing',
    purpose: 'Runs unit and integration tests for model detection, SQLite, and MCP security.',
  },
  {
    name: 'pipecat-ai / piper-tts / openwakeword / sounddevice',
    scope: 'Optional (Phase 2+)',
    purpose: 'Commented out in requirements.txt so text mode stays lightweight on 6 GB RAM hardware.',
  },
];
