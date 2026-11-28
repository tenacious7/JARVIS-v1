# JARVIS — Local-First Personal AI Assistant

Jarvis is a modular, local-first personal AI assistant engineered for Windows 10/11 PCs with modest hardware (e.g., NVIDIA GTX 1650 4 GB VRAM and dynamically detected system RAM).

- **Modern Local Desktop Web GUI:** Minimal dark interface served strictly on `http://127.0.0.1:8765` using Python's built-in `ThreadingHTTPServer` — no Electron, no external CDN dependencies required. Includes a **Permissions Manager** and **Spotify Web API (Official OAuth)** panel inside Settings.
- **Intelligent Three-Level Permission System & Confirmation State Machine:** Unique pending action IDs execute confirmed actions directly once (never looping `"yes"` back through the LLM), with narrowly scoped persistent SQLite consent for Level 1 (Low Risk) and optional time-limited Level 2 (Medium Risk), while Level 3 (High Risk) actions always require explicit confirmation and can never be remembered.
- **Real Conversational Memory:** SQLite + FTS5 full-text retrieval, multi-conversation management, rolling conversation summaries, conservative user-fact recall (including favourite Spotify playlist), active task context, and automatic reference resolution (*"Try again"*, *"Explain the second one"*, *"Close it"*, *"Use the same application"*, *"Play the previous playlist"*).
- **100% Local Inference:** Automatically detects your installed **Ollama** service and existing **Qwen** model with live streaming and instant stop generation. Never downloads AI models or voice weights automatically.
- **30 Guarded Windows, Spotify & Web MCP Tools:** Live CPU/RAM/GPU/VRAM/Disk monitoring, process inspection with publisher metadata, two-stage confirmed process termination (critical OS process blocklist), official **Spotify Web API** OAuth & verified playback (`spotify_control`, `spotify_status`, `spotify_devices`) with automatic Windows GSMTC/URI fallback, safe approved app/folder/file/website launching, confined file operations, and real multi-provider `web_search` + SSRF-hardened `fetch_webpage`.
- **Upgraded Local Voice Pipeline:** Continuous multi-segment voice recording (Pause/Resume without auto-submitting on silence, VAD, incremental **Whisper.cpp** STT, single Finish & Send submission), low-latency sentence-level streaming **Piper TTS** (begins speaking before the LLM finishes, sequential playback, instant interruption), and optional continuous `"Hey Jarvis"` wake-word listening via **openWakeWord**.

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

## Configuring Official Spotify Web API (Optional)

Jarvis supports official Spotify Web API playback control via **Spotipy**, reusing its existing local HTTP server on `http://127.0.0.1:8765/callback` (no extra port or web server).

1. **Install Spotipy manually:**
   ```powershell
   pip install spotipy
   ```
2. **Create a Spotify Developer app** at `https://developer.spotify.com/dashboard` and add this exact Redirect URI:
   ```text
   http://127.0.0.1:8765/callback
   ```
3. **Set environment variables** before launching Jarvis (never stored in code or logs):
   ```powershell
   setx SPOTIFY_CLIENT_ID "your_client_id"
   setx SPOTIFY_CLIENT_SECRET "your_client_secret"
   ```
4. Open Jarvis **Settings → Spotify Web API (Official OAuth)** and click **Connect Spotify**. OAuth tokens are cached locally in `JARVIS/data/spotify_token_cache.json` (gitignored) and removed cleanly when you click **Disconnect**. If Spotify Web API playback is unavailable (not connected, Free account, or no active device), Jarvis automatically falls back to local Windows media control and reports the reason honestly.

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
