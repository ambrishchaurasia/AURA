# ⚡ AURA — Your Autonomous Windows Copilot

**Stop context-switching. Just ask.**

AURA (**Agentic UI Routing Assistant**) turns plain English—typed or spoken—into real, deterministic actions across Windows and your browser. Ask *"Hey Aura, check my attendance"*, *"Open Notepad, write an essay on AI, and save it in Downloads"*, or *"Turn on dark mode and set volume to 40%"*, and watch your OS execute it in seconds.

---

## Why AURA?

Most AI assistants are trapped inside a chat box. Pure vision-based "computer use" agents take constant screenshots, cost a fortune, and miss buttons when windows move.

AURA bridges **LLM intelligence** with **native Windows UI Automation (`pywinauto` / Win32)** and **authenticated browser control (Playwright CDP)**—giving you:

- ⚡ **Sub-second execution** — Direct OS accessibility & Win32 APIs instead of slow screenshot guessing.
- 🎙️ **Always-ready Voice (`"Hey Aura"`)** — Local Whisper speech-to-text, Kokoro neural voice replies, and a screen-edge glow overlay.
- 🔒 **Runs Locally or in the Cloud** — Use bundled `llama.cpp` (`aura-qwen-0.5b`), Ollama, Gemini, or Claude Desktop via MCP.
- 🖥️ **Native Desktop App & Live Visualizer** — Clean glassmorphic desktop window with a real-time multi-agent pitch (`Chhetri`, `Bhutia`, `Chhangte`, `Jhingan`) and a distraction-free **Chat / Responses** view.

---

## Try Saying or Typing

- `"Open the portal and get today's timetable"`
- `"What is my attendance?"`
- `"In Notepad, write an essay on monkeys using AI and save in Downloads"`
- `"Turn on dark mode, set volume to 40%, and turn Bluetooth off"`
- `"Open Downloads in Explorer, sort by date, and find notes.txt"`
- `"Raise a portal ticket: hostel Wi-Fi is not working"`

---

## What Each Agent Can Do

| App / Agent | Player | Capabilities |
| :--- | :--- | :--- |
| **Browser & Portal** (`browser`) | **Chhetri** | • Persistent CDP-attached MyUPES sign-in (`login`, `session_status`, `keep_alive`)<br>• **Timetable:** Today's or multi-day schedule with rooms, instructors & overlap detection (`get_timetable`)<br>• **Attendance:** Instant all-course summary from the home dashboard (`get_attendance_summary`) or detailed date-range stats (`get_attendance`, `list_attendance_options`)<br>• **Support Tickets:** Auto-maps complaints to portal categories & submits (`create_service_request`)<br>• **Web:** Google search (`search`), open websites (`open_url`), and direct Q&A (`answer_question`) |
| **Notepad** (`notepad`) | **Chhangte** | • Launch, close, open new tabs, and handle existing-vs-new tab prompts (`open`, `new_file`, `close`)<br>• Foreground-verified typing, AI content composition, select all, copy, paste & clear (`type`, `select_all`, `copy`, `paste`, `clear_text`)<br>• Save and Save-As into target folders like `Downloads` / `Documents` (`save`, `save_as`) |
| **File Explorer** (`explorer`) | **Bhutia** | • Open Explorer and jump to any folder (`open`, `navigate`, `close`)<br>• Context-aware search, partial & ambiguous file matching, list items, sort views, inspect properties & copy paths (`search`, `open_item`, `list_items`, `sort`, `get_info`, `copy_path`)<br>• Create folders/files, select all, copy, paste & delete (`create_folder`, `create_file`, `select_all`, `copy`, `paste`, `delete`) |
| **Windows Settings** (`settings`) | **Jhingan** | • **Radios & Network:** Bluetooth & Wi-Fi on/off/restart, scan devices/networks, connect Wi-Fi, Airplane mode, network diagnostics, DNS flush<br>• **Sound:** Master & per-app volume/mute control, audio output device switching<br>• **Display & Power:** Brightness, Dark/Light mode, display & refresh-rate inspection/switching, battery, power plans, sleep/screen timeouts<br>• **System & UI:** Storage & system info, Windows Update check, Control Panel tasks, and any Settings toggle, dropdown, slider, or button (`navigate`, `read_page`, `set_toggle`, `select_option`, `set_value`, `click`) |

---

## How It Works

```text
  [ Desktop App ]       [ "Hey Aura" Voice ]       [ Claude Desktop ]
         │                       │                         │
         └───────────────┬───────┴─────────────────────────┘
                         ▼
         [ Orchestrator: Gemini / Local llama.cpp / MCP ]
                         │
                         ▼
         [ Agent Registry: Browser · Notepad · Explorer · Settings ]
                         │
              ┌──────────┴──────────┐
              ▼                     ▼
      [ pywinauto / Win32 ]   [ Playwright CDP ]
```

---

## Get Started in 2 Minutes

### 1. One-Time Setup
```cmd
install.bat
```
Creates `.venv`, installs dependencies (including `pywebview`, `pywinauto`, `playwright`, `faster-whisper`, `kokoro-onnx`), and downloads the local `llama.cpp` runtime + `aura-qwen-0.5b` model + Kokoro voice into `%LOCALAPPDATA%\AURA`.

*(Optional: add `GEMINI_API_KEY=...` in a `.env` file at the project root for Gemini cloud planning).*

### 2. Launch AURA Desktop App (UI + Voice)
Double-click **`run_desktop.bat`** or run:
```powershell
.venv\Scripts\python.exe desktop_app.py
```
Opens AURA in a native Windows window with **"Hey Aura"** voice control active in the background.

### 3. Other Ways to Run
- **Web Dashboard only:** Double-click `run_dashboard.bat` (or `.venv\Scripts\python.exe -m automation.api`) → [http://127.0.0.1:5000](http://127.0.0.1:5000)
- **System Tray Voice:** `.venv\Scripts\pythonw.exe -m automation.mcp.tray` (`--startup on` to launch with Windows)
- **Terminal Voice:** `.venv\Scripts\python.exe -m automation.mcp.voice` (`--push-to-talk` to use Enter)
- **Local SLM CLI:** `.venv\Scripts\python.exe -m automation.mcp.slm_client "open notepad and type hello"`

---

## Claude Desktop Integration (MCP)

Connect AURA directly to **Claude Desktop** as a local MCP server in `%APPDATA%\Claude\claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "aura": {
      "command": "E:\\mycodes\\AURA\\.venv\\Scripts\\python.exe",
      "args": ["-m", "automation.mcp"],
      "cwd": "E:\\mycodes\\AURA"
    }
  }
}
```
Exposes `aura_list_windows`, `aura_list_agents`, `aura_get_agent_info`, and `aura_execute_action` with thread-safe Windows COM initialization.

---

## Configuration Reference

| Variable | Purpose | Default |
| --- | --- | --- |
| `AURA_API_TOKEN` | Secret sent in `X-AURA-Token` for HTTP API calls | `aura-demo` |
| `AURA_ALLOWED_ORIGINS` | Allowed CORS origins | `http://127.0.0.1:5000,http://localhost:5000,null` |
| `AURA_SLM_MODEL` | Local GGUF model (`aura-qwen-0.5b`, `aura-qwen-1.5b`, `llama3.2-3b`, or path) | `aura-qwen-0.5b` |
| `AURA_SLM_URL` | External OpenAI-compatible URL (e.g. Ollama `http://127.0.0.1:11434/v1`) | Bundled `llama.cpp` |
| `AURA_WHISPER_MODEL` / `AURA_WHISPER_DEVICE` | Whisper model size & compute device (`cpu` / `cuda`) | `base.en` / `cpu` |
| `AURA_MIC_THRESHOLD` | Fixed mic loudness threshold (`0–1`) | Adaptive room noise |
| `AURA_VOICE` | Kokoro TTS voice name | `af_heart` |
