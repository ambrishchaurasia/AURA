# AURA

**Agentic UI Routing Assistant** — a Windows desktop and browser automation engine controlled via a native Desktop App, Web Dashboard, local Voice (`"Hey Aura"`), small local LLMs, Gemini, or MCP clients like Claude Desktop.

---

## Capabilities by App

### Browser & MyUPES Portal (`browser`)
- **Portal Session:** Persistent CDP-attached Chrome/Edge login (`login`, `session_status`, `keep_alive`)
- **Timetable:** Read MyUPES Academic Timetable with rooms, instructors, and overlap detection (`get_timetable`)
- **Attendance:** Read all-course percentages from the home dashboard (`get_attendance_summary`) or detailed date-range stats (`get_attendance`, `list_attendance_options`)
- **Ticketing:** File portal support tickets with automatic department/category mapping (`create_service_request`)
- **Web:** Open URLs (`open_url`), run web searches (`search`), and answer factual questions from results (`answer_question`)

### Notepad (`notepad`)
- **Window & Tabs:** Launch, close, open new tabs, and handle existing-vs-new tab clarification (`open`, `new_file`, `close`)
- **Text Editing:** Foreground-verified typing, AI-generated text/essays, select all, copy, paste, and clear (`type`, `select_all`, `copy`, `paste`, `clear_text`)
- **Saving:** Save and Save-As with folder targeting (e.g. `Downloads`, `Documents`) and overwrite handling (`save`, `save_as`)

### File Explorer (`explorer`)
- **Navigation:** Open Explorer, navigate to folders, and close (`open`, `navigate`, `close`)
- **Search & Inspect:** Context-aware search with partial/ambiguous matching, list items, sort views, get properties, and copy paths (`search`, `open_item`, `list_items`, `sort`, `get_info`, `copy_path`)
- **File Management:** Create folders/files, select all, copy, paste, and delete (`create_folder`, `create_file`, `select_all`, `copy`, `paste`, `delete`)

### Windows Settings & System (`settings`)
- **Network & Radios:** Bluetooth & Wi-Fi on/off/restart, Bluetooth device scan/check, Wi-Fi network scan/connect, Airplane mode, network diagnostics, DNS flush
- **Audio:** Master & per-app volume/mute control, audio output device listing and switching
- **Display & Power:** Screen brightness, Dark/Light theme, display & refresh-rate inspection/switching, battery status, power plans, sleep/screen timeouts
- **System & UI Controls:** Storage & system info, Windows Update check, Control Panel tasks, and generic Settings page navigation/toggles/dropdowns/sliders/buttons (`navigate`, `read_page`, `get_toggle`, `set_toggle`, `select_option`, `set_value`, `click`)

### Interfaces & Orchestration
- **Native Desktop App (`run_desktop.bat` / `desktop_app.py`):** PyWebView window with `"Hey Aura"` voice control auto-started in the background
- **Web Dashboard (`run_dashboard.bat`):** Football-pitch multi-agent visualizer (`Chhetri`, `Bhutia`, `Chhangte`, `Jhingan`), **Chat / Responses** text panel, and resizable/hideable **Activity** logs
- **Voice Control (`automation.mcp.voice` / `tray`):** Local Whisper (`faster-whisper`) wake-word/push-to-talk, Kokoro neural TTS, screen-edge glow overlay, and system tray launcher
- **LLM & MCP Layer:** Model-agnostic planning via Gemini (`LLMOrchestrator`), local `llama.cpp` / Ollama (`slm_client.py`), offline rule fallback (`SimplePlanner`), and MCP server (`aura_list_windows`, `aura_list_agents`, `aura_get_agent_info`, `aura_execute_action`)

---

## Quick Start

1. **One-time setup** (creates `.venv`, installs dependencies, and downloads local models + voice):
   ```cmd
   install.bat
   ```
   *(Optional: add `GEMINI_API_KEY=...` in a `.env` file at the repo root for cloud planning).*

2. **Launch as a Desktop App (with Voice auto-started):**
   Double-click `run_desktop.bat` or run:
   ```powershell
   .venv\Scripts\python.exe desktop_app.py
   ```

3. **Launch Web Dashboard only:**
   Double-click `run_dashboard.bat` or run:
   ```powershell
   .venv\Scripts\python.exe -m automation.api
   ```
   Open [http://127.0.0.1:5000](http://127.0.0.1:5000) in your browser (or open `dashboard/index.html` directly for simulation mode).

---

## Small Local Model & Voice

`python -m automation.mcp.slm_client "open notepad and type hello"` starts the MCP server over stdio and drives it with a small local model via bundled `llama.cpp` (started hidden on first use, stopped on exit).

| Variable | Purpose |
| --- | --- |
| `AURA_SLM_URL` | Use an OpenAI-compatible server instead of bundled `llama.cpp`, e.g. `http://127.0.0.1:11434/v1` for Ollama. |
| `AURA_SLM_MODEL` | Default: `aura-qwen-0.5b`. `install.bat 1.5b` adds `aura-qwen-1.5b`; `install.bat llama` adds `llama3.2-3b`. |
| `AURA_REPLY_MODEL` | Model for spoken replies / web answers. Default: same as `AURA_SLM_MODEL`. |

### Voice Commands
- `.venv\Scripts\pythonw.exe -m automation.mcp.tray` — runs in the system tray (`--app` also opens the desktop window; `--startup on|off` toggles start with Windows).
- `.venv\Scripts\python.exe -m automation.mcp.voice` — runs in a terminal (`--push-to-talk` uses Enter instead of `"Hey Aura"`).

| Variable | Purpose |
| --- | --- |
| `AURA_WHISPER_MODEL` | Whisper model size. Default: `base.en`. |
| `AURA_WHISPER_DEVICE` | `cpu` (default) or `cuda`. |
| `AURA_MIC_THRESHOLD` | Fixed loudness (0–1) for speech detection. Default: adaptive room noise. |
| `AURA_VOICE` | Kokoro voice name. Default: `af_heart`. |

### Fine-tuning
`automation/mcp/finetune/` generates training data (`make_dataset.py` from `commands.py`, `replies.py`, and `squad_answers.py`), fine-tunes Qwen2.5 Instruct with LoRA (`train.py` / `train.pbs`), and scores GGUF models with `python -m automation.mcp.slm_eval`.

---

## HTTP API

`python -m automation.api` serves `POST /api/execute`, `GET/POST /api/voice`, and the dashboard on `http://127.0.0.1:5000`.

| Variable | Purpose |
| --- | --- |
| `AURA_API_TOKEN` | Shared secret sent in `X-AURA-Token` header. Default: `aura-demo`. |
| `AURA_ALLOWED_ORIGINS` | Comma-separated CORS origins. Default: `http://127.0.0.1:5000,http://localhost:5000,null`. |

Flask debug mode is off unless `AURA_DEBUG=1`.

---

## Claude Desktop Setup

Add to `%APPDATA%\Claude\claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "aura": {
      "command": "E:\\mycodes\\AURA\\.venv\\Scripts\\python.exe",
      "args": [
        "-m",
        "automation.mcp"
      ],
      "cwd": "E:\\mycodes\\AURA"
    }
  }
}
```
