# Third-Party Open-Source References & Licensing

Jarvis studies and draws architectural inspiration from several open-source projects.
This document tracks each project's repository, license, architectural reuse scope, and compliance obligations.

---

## 1. OpenJarvis
- **Repository:** `https://github.com/open-jarvis/openjarvis`
- **License:** Apache License 2.0 (with explicit patent grant)
- **What Jarvis Reuses Architecturally:**
  - Separation of **Intelligence** (dynamic model catalog & selection), **Engine** (`BaseLLMProvider` / `InferenceEngine` abstraction supporting Ollama, llama.cpp, LM Studio), **Agentic Orchestration**, and **Tools & Memory**.
  - Local-first design with zero forced cloud dependencies.
- **Compliance Notes:** Any code directly adapted from OpenJarvis must retain original Apache-2.0 copyright notices and document modifications.

## 2. Friday — Tony Stark Demo
- **Repository:** `https://github.com/SAGAR-TAMANG/friday-tony-stark-demo`
- **License:** MIT License
- **What Jarvis Reuses Architecturally:**
  - Clean decoupling between conversational orchestration and **MCP (Model Context Protocol)** tool registration/execution.
  - Separation between voice processing and agent tool execution.
- **What Jarvis Explicitly Excludes:**
  - Cloud LLM providers (Gemini / OpenAI), Sarvam STT/TTS, and LiveKit Cloud transport are **not** used. All inference and voice pathways in Jarvis are local-only.
- **Compliance Notes:** Retain MIT copyright and permission notices for any adapted snippets.

## 3. Pipecat
- **Repository:** `https://github.com/pipecat-ai/pipecat`
- **License:** BSD 2-Clause "Simplified" License
- **What Jarvis Reuses Architecturally:**
  - Frame-oriented local audio pipeline design (`AudioInput -> WakeWord -> STT -> Orchestrator/LLM -> TTS -> AudioOutput`) prepared in `voice/pipecat_pipeline.py`.
  - Configured exclusively for local transports and local providers (no cloud API keys).
- **Compliance Notes:** Retain BSD 2-Clause copyright notice and disclaimer when integrating `pipecat-ai`.

## 4. Piper TTS
- **Repository:** `https://github.com/OHF-Voice/piper1-gpl`
- **License:** GNU General Public License v3.0 or later (`GPL-3.0-or-later`)
- **What Jarvis Reuses Architecturally:**
  - Optional local neural TTS interface in `voice/text_to_speech.py` supporting locally installed `.onnx` voice models.
- **Important Licensing Notice:**
  - Because `OHF-Voice/piper1-gpl` is licensed under **GPL-3.0-or-later**, linking directly against `piper-tts` in a distributed binary or package triggers GPL-3.0 copyleft requirements for the combined work.
  - To preserve clean modularity and licensing clarity, Jarvis keeps Piper strictly optional and supports invocation via isolated subprocess CLI (`piper`) as well as optional Python library integration.

## 5. Additional Optional Local Voice Components
- **whisper.cpp** (`https://github.com/ggml-org/whisper.cpp`) — MIT License. Local CPU-friendly speech-to-text interface in `voice/speech_to_text.py`.
- **openWakeWord** (`https://github.com/dscripka/openWakeWord`) — Apache License 2.0. Local wake-word interface for `"Hey Jarvis"` in `voice/wake_word.py`.
