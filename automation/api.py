import atexit
import hmac
import os
import pathlib
import secrets
import subprocess
import sys
import threading
import time
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

# Automatically ensure project root is in sys.path
ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation.core.llm_orchestrator import LLMOrchestrator
from automation.core.registry import registry

app = Flask(__name__)

# Default allowed origins for local dev if not specified
raw_origins = os.environ.get("AURA_ALLOWED_ORIGINS", "http://127.0.0.1:5000,http://localhost:5000,null")
ALLOWED_ORIGINS = [o.strip() for o in raw_origins.split(",") if o.strip()]
if ALLOWED_ORIGINS:
    CORS(app, origins=ALLOWED_ORIGINS)

# Default token to 'aura-demo' if not specified
API_TOKEN = os.environ.get("AURA_API_TOKEN", "aura-demo")
os.environ["AURA_API_TOKEN"] = API_TOKEN

@app.before_request
def require_token():
    # CORS preflights cannot carry custom headers; they execute nothing.
    if request.method == "OPTIONS":
        return None
    # Only protect API endpoints; allow static dashboard files to be served freely
    if request.path.startswith("/api/"):
        sent = request.headers.get("X-AURA-Token", "")
        if not hmac.compare_digest(sent.encode(), API_TOKEN.encode()):
            return jsonify({"error": "Missing or invalid X-AURA-Token"}), 401

# Initialize singletons
try:
    planner = LLMOrchestrator()
except ValueError as e:
    print(f"Failed to initialize LLM Orchestrator: {e}")
    planner = None

@app.route("/api/execute", methods=["POST"])
def execute_prompt():
    data = request.json
    if not data or "prompt" not in data:
        return jsonify({"error": "No prompt provided"}), 400

    prompt = data["prompt"]
    print(f"\n[API] Received prompt: {prompt}")

    if not planner:
        return jsonify({
            "status": "error",
            "message": "LLM Orchestrator is offline. Missing API Key?",
            "steps": []
        }), 500

    # 1. Parse actions via LLM
    actions = []
    message = ""
    if planner:
        try:
            plan_result = planner.plan(prompt)
            actions = plan_result.get("actions", [])
            message = plan_result.get("message", "")
        except Exception as e:
            print(f"[API] LLM planning error: {e}")

    # Fallback to SimplePlanner if LLM produces no actions
    if not actions:
        from automation.core.planner import SimplePlanner
        rule_planner = SimplePlanner()
        actions = rule_planner.plan(prompt)

    if not actions and not message:
        return jsonify({
            "status": "error",
            "message": "Could not understand the command.",
            "steps": []
        })

    # 2. Execute actions
    import re
    steps_results = []
    step_outputs = {}
    task_status = "COMPLETED"
    
    def resolve_vars(val):
        if isinstance(val, dict):
            return {k: resolve_vars(v) for k, v in val.items()}
        elif isinstance(val, list):
            return [resolve_vars(v) for v in val]
        elif isinstance(val, str) and "{{" in val:
            pattern = r"\{\{step_(\d+)(?:\.([a-zA-Z0-9_]+))?\}\}"
            def repl(match):
                s_id = int(match.group(1))
                field = match.group(2) or "details"
                if s_id in step_outputs:
                    res_obj = step_outputs[s_id]
                    return str(res_obj.get(field, res_obj.get("details", "")))
                return match.group(0)
            return re.sub(pattern, repl, val)
        return val

    for idx, act in enumerate(actions, 1):
        agent_name = act.get("agent", "unknown")
        action_name = act.get("action")
        raw_params = act.get("params", {})
        params = resolve_vars(raw_params)

        print(f"  [Step {idx}] {agent_name} -> {action_name} {params}")
        
        agent = registry.get_agent(agent_name)
        if agent:
            result = agent.execute(action_name, params)
        else:
            result = {
                "status": "failure",
                "action": action_name,
                "details": f"Unknown agent: {agent_name}",
                "duration_ms": 0
            }

        step_outputs[idx] = result
        if "answer" not in result and "details" in result:
            result["answer"] = result["details"]

        steps_results.append({
            "step": idx,
            "agent": agent_name,
            "action": action_name,
            "params": params,
            "status": result.get("status"),
            "details": result.get("details", ""),
            "duration_ms": result.get("duration_ms", 0)
        })

        if result.get("status") == "failure":
            task_status = "FAILED"
            break

    return jsonify({
        "status": task_status,
        "prompt": prompt,
        "steps": steps_results,
        "message": message
    })


# ── Voice Control Subprocess Manager ─────────────────────────────────────────
_voice_proc = None
_voice_log_offset = 0
_voice_lock = threading.Lock()


def _voice_log_path() -> pathlib.Path:
    log_dir = pathlib.Path(os.environ.get("AURA_DATA_DIR") or pathlib.Path(os.environ.get("LOCALAPPDATA", ".")) / "AURA")
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir / "voice.log"


def _voice_running() -> bool:
    return _voice_proc is not None and _voice_proc.poll() is None


def _voice_ready() -> bool:
    if not _voice_running():
        return False
    try:
        with open(_voice_log_path(), "r", encoding="utf-8", errors="ignore") as f:
            f.seek(_voice_log_offset)
            return 'Say "hey aura"' in f.read()
    except Exception:
        return False


def _stop_voice():
    global _voice_proc
    with _voice_lock:
        if _voice_proc is not None and _voice_proc.poll() is None:
            try:
                _voice_proc.terminate()
                _voice_proc.wait(timeout=3)
            except Exception:
                try:
                    _voice_proc.kill()
                except Exception:
                    pass
        _voice_proc = None


atexit.register(_stop_voice)


@app.route("/api/voice", methods=["GET", "POST"])
def voice_control():
    global _voice_proc, _voice_log_offset
    if request.method == "GET":
        running = _voice_running()
        err = None
        if not running and _voice_proc is not None and _voice_proc.returncode not in (None, 0):
            try:
                tail = _voice_log_path().read_text(encoding="utf-8", errors="ignore").strip().splitlines()[-3:]
                err = " | ".join(tail) or f"Voice exited with code {_voice_proc.returncode}"
            except Exception:
                err = f"Voice exited with code {_voice_proc.returncode}"
            _voice_proc = None
        return jsonify({"running": running, "ready": _voice_ready(), "error": err})

    data = request.get_json(silent=True) or {}
    want = data.get("enabled")
    if want is None:
        want = not _voice_running()

    if not want:
        _stop_voice()
        return jsonify({"running": False, "ready": False, "status": "off"})

    with _voice_lock:
        if _voice_running():
            return jsonify({"running": True, "ready": _voice_ready(), "status": "on"})
        log_file = _voice_log_path()
        _voice_log_offset = log_file.stat().st_size if log_file.exists() else 0
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        py_exe = pathlib.Path(sys.executable)
        if py_exe.name.lower() == "pythonw.exe" and py_exe.with_name("python.exe").exists():
            py_exe = py_exe.with_name("python.exe")
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT)
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        f = open(log_file, "a", encoding="utf-8", buffering=1)
        _voice_proc = subprocess.Popen(
            [str(py_exe), "-m", "automation.mcp.voice"],
            cwd=str(ROOT),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=f,
            stderr=subprocess.STDOUT,
            creationflags=flags,
        )

    time.sleep(0.5)
    if not _voice_running():
        try:
            tail = _voice_log_path().read_text(encoding="utf-8", errors="ignore").strip().splitlines()[-3:]
            err_msg = " | ".join(tail) or "Voice process exited immediately."
        except Exception:
            err_msg = "Voice process failed to start."
        return jsonify({"running": False, "ready": False, "status": "error", "error": err_msg}), 500

    return jsonify({"running": True, "ready": _voice_ready(), "status": "on"})

# Serve Mission Control Dashboard
if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    DASHBOARD_DIR = os.path.join(sys._MEIPASS, "dashboard")
else:
    DASHBOARD_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "dashboard"))

@app.route("/")
def index():
    return send_from_directory(DASHBOARD_DIR, "index.html")

@app.route("/<path:filename>")
def serve_static(filename):
    return send_from_directory(DASHBOARD_DIR, filename)

if __name__ == "__main__":
    print("=======================================")
    print(" AURA Backend API & Dashboard Started")
    print(" Web UI: http://127.0.0.1:5000")
    print("=======================================")
    # The Werkzeug debugger allows code execution; opt in with AURA_DEBUG=1 only.
    app.run(host="127.0.0.1", port=5000, debug=os.environ.get("AURA_DEBUG") == "1")
