# Third-Party Open-Source References & Licensing

Jarvis studies and draws architectural inspiration from open-source projects and integrates optional local components. This document tracks each project's repository, license, architectural reuse scope, and compliance obligations.

---

## 1. OpenJarvis
- **Repository:** `https://github.com/open-jarvis/openjarvis`
- **License:** Apache License 2.0 (with explicit patent grant)
- **What Jarvis Reuses Architecturally:**
  - Separation of **Intelligence** (dynamic model catalog & selection), **Engine** (`BaseLLMProvider` / `InferenceEngine` abstraction with streaming support), **Agentic Orchestration**, and **Tools & Memory**.
- **Compliance Notes:** Retain Apache-2.0 notices for any adapted files.

## 2. Friday — Tony Stark Demo
- **Repository:** `https://github.com/SAGAR-TAMANG/friday-tony-stark-demo`
- **License:** MIT License
- **What Jarvis Reuses Architecturally:**
  - Clean decoupling between conversational orchestration and **MCP (Model Context Protocol)** tool registration/execution.
- **Excluded:** Cloud LLMs (Gemini/OpenAI), Sarvam STT/TTS, and LiveKit Cloud are excluded; Jarvis runs strictly offline.

## 3. Pipecat
- **Repository:** `https://github.com/pipecat-ai/pipecat`
- **License:** BSD 2-Clause "Simplified" License
- **What Jarvis Reuses Architecturally:**
  - Frame-oriented local audio pipeline topology prepared in `voice/pipecat_pipeline.py`, restricted strictly to `local_audio` transport.

## 4. Piper TTS
- **Repository:** `https://github.com/OHF-Voice/piper1-gpl`
- **License:** GNU General Public License v3.0 or later (`GPL-3.0-or-later`)
- **Compliance Notes:**
  - Because `OHF-Voice/piper1-gpl` is licensed under **GPL-3.0-or-later**, Jarvis keeps Piper strictly optional and prefers isolated CLI subprocess invocation (`piper.exe`) to preserve clean licensing boundaries alongside optional `piper-tts` Python API support.

## 5. Additional Optional Local Components
- **whisper.cpp** (`https://github.com/ggml-org/whisper.cpp`) — MIT License. Local CPU-friendly speech-to-text adapter in `voice/speech_to_text.py`.
- **openWakeWord** (`https://github.com/dscripka/openWakeWord`) — Apache License 2.0. Optional continuous `"Hey Jarvis"` wake-word detection in `voice/wake_word.py`.
- **psutil** (`https://github.com/giampaolo/psutil`) — BSD 3-Clause License. Optional enhanced process/CPU/RAM inspection (Jarvis falls back cleanly to Windows `kernel32` / `tasklist` / `nvidia-smi` or Linux `/proc` when not installed).
- **DuckDuckGo Instant Answer API** — Optional public lookup endpoint invoked only when `web_search` is enabled and explicitly requested; zero API keys or paid services.
