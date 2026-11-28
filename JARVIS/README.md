# JARVIS — Local-First Personal AI Assistant (Phase 1)

Jarvis is a modular, local-first personal AI assistant engineered for Windows 10/11 machines with modest hardware (6 GB RAM / 4 GB VRAM, e.g., AMD Ryzen 5 + NVIDIA GTX 1650).

- **100% Local Operation:** Uses your locally installed **Ollama** service and existing **Qwen** model. Zero paid cloud APIs, zero automatic model downloads, zero cloud fallbacks.
- **Unified Central Orchestrator:** One central brain (`core/orchestrator.py`) coordinating local LLM inference, SQLite conversation memory, validated MCP tools, security permissions, and optional local voice interfaces.
- **Lightweight & Safe:** Single-active-session guard protects RAM/VRAM; optional voice dependencies are lazily checked so text mode always works out of the box.

---

## Architecture Overview

```text
USER (Text / Optional Future Voice)
  │
  ▼
[Voice Subsystem — Optional in Phase 1]
  AudioManager → openWakeWord ("Hey Jarvis") → Whisper.cpp
  │
  ▼
CENTRAL JARVIS ORCHESTRATOR (core/orchestrator.py)
  ├── Local LLM Layer (ai/ollama_provider.py + core/model_detector.py)
  ├── Intent Router & Single-Session Task Guard
  ├── Security Policy & Input Validator (security/)
  ├── MCP Tool Registry & Executor (mcp/)
  └── SQLite Conversation Memory & Retriever (memory/)
  │
  ▼
[Voice Output — Optional in Phase 1]
  Piper TTS (local ONNX) → AudioManager (Speaker)
```

---

## Quick Start (Windows 10/11)

### Prerequisites
1. **Python 3.10+** installed and added to `PATH`.
2. **Ollama** installed and running locally with your Qwen model already pulled (verify via `ollama list`).

### Launch via `start.bat`
Simply double-click **`start.bat`** inside the `JARVIS/` folder (or run `start.bat` from Command Prompt / PowerShell).

On first launch, `start.bat` will:
1. Open the `JARVIS` project directory.
2. Verify Python and required configuration files.
3. Activate `.venv` if present — or offer a safe prompt to create `.venv` and install lightweight Phase 1 packages (`PyYAML`, `httpx`, `pytest`) without downloading any AI models.
4. Start `main.py`, auto-detect Ollama and your installed Qwen model, initialize SQLite memory and MCP tools, and open the interactive terminal.

### Manual Setup (Alternative)
```powershell
cd JARVIS
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

### Diagnostics Check (Non-Interactive)
```powershell
python main.py --check
```

---

## Terminal Commands

| Command | Description |
|---|---|
| `/help` | List available commands |
| `/status` | Inspect Ollama, active model, MCP tools, SQLite memory, voice readiness, and host diagnostics |
| `/model` | List all locally installed Ollama models |
| `/model <name>` | Switch to another already-installed local model (persisted to `data/selected_model.json`) |
| `/model refresh` | Re-scan local Ollama models |
| `/voice` | Inspect optional local voice component configuration |
| `/tools` | Display registered MCP tools and security tiers |
| `/history` | View recent conversation turns stored in SQLite |
| `/clear` | Clear messages from the active session |
| `/exit` | Shut down Jarvis cleanly |

---

## How Ollama & Qwen Auto-Detection Works

At startup, `core/model_detector.py` executes a strict local-only detection sequence:
1. Locates the `ollama` binary (`PATH` or `%LOCALAPPDATA%\Programs\Ollama\ollama.exe`).
2. Queries `http://127.0.0.1:11434/api/tags` and `/api/version` (configurable in `config/models.yaml`).
3. Dynamically reads all locally installed models — **no model name is ever hardcoded**.
4. Evaluates selection priority (`config/models.yaml`):
   1. **Previously selected model** (loaded from `data/selected_model.json`, if still installed).
   2. **Qwen family model** (matches `qwen`, `qwen2`, `qwen2.5`, `qwen3` dynamically; picks the smallest footprint when multiple Qwen variants exist to protect 6 GB RAM / 4 GB VRAM).
   3. **Fallback** (first available locally installed model).
   4. If Ollama is stopped or no models exist, prints clear recovery instructions without crashing or downloading anything.

---

## Reference Repositories & Reuse Strategy

To clone the four reference repositories locally into `vendor/references/` for architectural study:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\clone_references.ps1
```

See [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md) for license details (Apache-2.0 for OpenJarvis, MIT for Friday, BSD-2-Clause for Pipecat, and **GPL-3.0-or-later** for `OHF-Voice/piper1-gpl`).

---

## Running Unit Tests

Using `unittest` (zero external dependencies required):
```powershell
python -m unittest discover -s tests -v
```

Or using `pytest` (when installed from `requirements.txt`):
```powershell
pytest -v
```

---

## Pushing to GitHub

```powershell
cd JARVIS
git init
git add .
git commit -m "Phase 1: Jarvis local-first core orchestrator, Ollama detection, MCP, and SQLite memory"
git branch -M main
git remote add origin https://github.com/<your-username>/<your-repo>.git
git push -u origin main
```

`.gitignore` automatically excludes `.venv/`, SQLite database files (`data/*.db`), logs, local model weights, and `vendor/references/`.
