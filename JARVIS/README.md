# JARVIS — Local-First Personal AI Assistant

Jarvis is a modular, local-first personal AI assistant engineered for Windows 10/11 PCs with modest hardware (e.g., NVIDIA GTX 1650 4 GB VRAM and dynamically detected system RAM).

- **Modern Local Desktop Web GUI:** Minimal dark interface served strictly on `http://127.0.0.1:8765` using Python's built-in `ThreadingHTTPServer` — no Electron, no cloud services, no external CDN dependencies required. Includes a **Permissions Manager** inside Settings and clear confirmation dialogs for medium- and high-risk actions.
- **Intelligent Three-Level Permission System & Confirmation State Machine:** Unique pending action IDs execute confirmed actions directly once (never looping `"yes"` back through the LLM), with narrowly scoped persistent SQLite consent for Level 1 (Low Risk) and optional time-limited Level 2 (Medium Risk), while Level 3 (High Risk) actions always require explicit confirmation and can never be remembered.
- **Real Conversational Memory:** SQLite + FTS5 full-text retrieval, multi-conversation management, rolling conversation summaries, conservative user-fact recall (including favourite Spotify playlist), active task context, and automatic reference resolution (*"Try again"*, *"Explain the second one"*, *"Close it"*, *"Use the same application"*, *"Play the previous playlist"*).
- **100% Local Inference:** Automatically detects your installed **Ollama** service and existing **Qwen** model with live streaming and instant stop generation. Never downloads AI models or voice weights automatically.
- **26 Guarded Windows & MCP Tools:** Live CPU/RAM/GPU/VRAM/Disk monitoring, process inspection with publisher metadata, two-stage confirmed process termination (critical OS process blocklist), local Windows Spotify detection + URI deep-linking + GSMTC playback verification, safe approved app/folder/file/website launching, confined file operations (including `move_file`), and optional online search.
- **Optional Local Voice Pipeline:** Push-to-talk via browser/local mic + **Whisper.cpp**, offline markdown-cleaned **Piper TTS** with immediate interruption, and optional continuous `"Hey Jarvis"` wake-word listening via **openWakeWord**.

---

## Launching Jarvis on Windows

Ensure Ollama is running locally with your Qwen model (`ollama list`), then double-click **`start.bat`** inside `JARVIS/` (or run from Command Prompt / PowerShell):

```bat
cd JARVIS
start.bat
```

`start.bat` uses your existing system Python without automatically creating virtual environments, upgrading pip, or downloading packages. By default, `main.py` starts the local web server at `http://127.0.0.1:8765` and opens the GUI in your browser.

### Optional Launch Flags
```powershell
# Launch in classic terminal-only CLI mode
python main.py --cli

# Run non-interactive startup diagnostics and exit
python main.py --check

# Start GUI server on a custom localhost port without auto-opening a browser tab
python main.py --port 8770 --no-browser
```

---

## Configuring Optional Local Voice Models

Text chat, conversational memory, GUI, and system tools work immediately with **zero** voice dependencies installed. To enable offline voice locally:

1. **Install optional Python packages manually (only if needed):**
   ```powershell
   pip install sounddevice numpy piper-tts openwakeword
   ```
   *(Optional enhanced process telemetry: `pip install psutil`)*

2. **Whisper.cpp (Local Speech-to-Text):**
   - Download a Windows release of `whisper.cpp` (`whisper-cli.exe`) from `https://github.com/ggml-org/whisper.cpp/releases`.
   - Place a lightweight GGML model (e.g., `ggml-base.en.bin`) in `JARVIS\data\models\whisper\ggml-base.en.bin`.
   - Set `components.speech_to_text.executable_path` in `config\voice.yaml` (or add `whisper-cli.exe` to your Windows `PATH`).

3. **Piper TTS (Offline Text-to-Speech — GPL-3.0-or-later):**
   - Download a Piper voice `.onnx` and matching `.onnx.json` file (e.g., `en_US-lessac-medium.onnx`) into `JARVIS\data\models\piper\`.
   - Ensure `piper.exe` is in `PATH` or `piper-tts` is installed in Python.

4. **openWakeWord (Optional Continuous `"Hey Jarvis"` Wake Word):**
   - Place the local `hey_jarvis.onnx` wake-word model in `JARVIS\data\models\wakeword\hey_jarvis.onnx`.
   - Enable Voice, Wake Word, and Continuous Listening inside the Jarvis **Settings** view.

---

## Running the Full Test Suite

Using Python's built-in `unittest` (zero external test runner required):
```powershell
cd JARVIS
python -m unittest discover -s tests -v
```

Or using `pytest`:
```powershell
cd JARVIS
pytest -v
```

---

## Reference Repositories & Licensing

Run `scripts\clone_references.ps1` to clone OpenJarvis, Friday, Pipecat, and Piper locally into `vendor\references\`:
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\clone_references.ps1
```

See [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md) for complete license documentation.
