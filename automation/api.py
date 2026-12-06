import atexit
import hmac
import json
import os
import pathlib
import re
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

_clarification_lock = threading.Lock()
_pending_clarification = None


def _format_step_details(result: dict) -> str:
    """Return human-readable details from a step result, falling back to structured data."""
    details = str(result.get("details") or "").strip()
    if details:
        return details
    data = result.get("data")
    if not data:
        return ""
    if isinstance(data, dict):
        if "answer" in data and data["answer"]:
            return str(data["answer"])
        if "message" in data and data["message"]:
            return str(data["message"])
    try:
        return json.dumps(data, indent=2, ensure_ascii=False)
    except Exception:
        return str(data)


def _resolve_vars(val, step_outputs: dict):
    if isinstance(val, dict):
        return {k: _resolve_vars(v, step_outputs) for k, v in val.items()}
    if isinstance(val, list):
        return [_resolve_vars(v, step_outputs) for v in val]
    if isinstance(val, str) and "{{" in val:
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


def _execute_actions(actions: list, step_outputs: dict | None = None, start_idx: int = 1):
    """Execute a sequence of planned actions, pausing on failure or clarification."""
    global _pending_clarification
    steps_results = []
    if step_outputs is None:
        step_outputs = {}
    task_status = "COMPLETED"
    clarification = None

    for offset, act in enumerate(actions):
        idx = start_idx + offset
        agent_name = act.get("agent", "unknown")
        action_name = act.get("action")
        raw_params = act.get("params", {})
        params = _resolve_vars(raw_params, step_outputs)

        print(f"  [Step {idx}] {agent_name} -> {action_name} {params}")

        agent = registry.get_agent(agent_name)
        if agent:
            result = agent.execute(action_name, params)
        else:
            result = {
                "status": "failure",
                "action": action_name,
                "details": f"Unknown agent: {agent_name}",
                "duration_ms": 0,
            }

        details = _format_step_details(result)
        step_outputs[idx] = result
        if "answer" not in result and details:
            result["answer"] = details

        step_data = result.get("data") or {}
        steps_results.append({
            "step": idx,
            "agent": agent_name,
            "action": action_name,
            "params": params,
            "status": result.get("status"),
            "details": details,
            "data": step_data,
            "duration_ms": result.get("duration_ms", 0),
        })

        if result.get("status") == "needs_clarification":
            options = step_data.get("options") or []
            with _clarification_lock:
                _pending_clarification = {
                    "agent": agent_name,
                    "action": action_name,
                    "question": details,
                    "options": options,
                    "remaining_actions": list(actions[offset + 1:]),
                    "step_outputs": step_outputs,
                    "step_idx": idx,
                }
            task_status = "NEEDS_CLARIFICATION"
            clarification = {
                "agent": agent_name,
                "question": details,
                "options": options,
            }
            break

        if result.get("status") == "failure":
            task_status = "FAILED"
            break

    return steps_results, task_status, clarification


def _is_cancel_reply(text: str) -> bool:
    from automation.agents.explorer_search import _CANCEL_WORDS
    cleaned = re.sub(r"[^\w\s.\-]", " ", (text or "").lower()).strip()
    tokens = [t for t in cleaned.split() if t]
    return cleaned in _CANCEL_WORDS or (len(tokens) <= 2 and any(t in _CANCEL_WORDS for t in tokens))


@app.route("/api/execute", methods=["POST"])
def execute_prompt():
    global _pending_clarification
    data = request.json
    if not data or "prompt" not in data:
        return jsonify({"error": "No prompt provided"}), 400

    prompt = str(data["prompt"]).strip()
    print(f"\n[API] Received prompt: {prompt}")

    if not planner:
        return jsonify({
            "status": "error",
            "message": "LLM Orchestrator is offline. Missing API Key?",
            "steps": []
        }), 500

    # Check if we are awaiting a user clarification reply (e.g. "1", "2", or file name)
    with _clarification_lock:
        pending = _pending_clarification
        _pending_clarification = None

    if pending is not None:
        if data.get("clarification_cancel") or _is_cancel_reply(prompt):
            return jsonify({
                "status": "CANCELLED",
                "prompt": prompt,
                "steps": [],
                "message": "Cancelled."
            })

        from automation.agents.explorer_search import resolve_choice
        options = pending.get("options") or []
        picked = None
        if data.get("option_index") is not None:
            try:
                opt_idx = int(data["option_index"])
                picked = next((o for o in options if o.get("index") == opt_idx), None)
            except (TypeError, ValueError):
                picked = None
        if picked is None:
            picked = resolve_choice(prompt, options)

        if picked is not None:
            follow_action = picked.get("action") or "open_item"
            follow_params = picked.get("params") if isinstance(picked.get("params"), dict) else {"filename": picked["path"]}
            resume_actions = [{"agent": pending["agent"], "action": follow_action, "params": follow_params}] + list(pending.get("remaining_actions") or [])
            steps_results, task_status, clarification = _execute_actions(
                resume_actions,
                step_outputs=pending.get("step_outputs") or {},
                start_idx=pending.get("step_idx", 1),
            )
            reply_msg = clarification["question"] if clarification else (
                next((s["details"] for s in reversed(steps_results) if s.get("details")), "Done.")
            )
            payload = {
                "status": task_status,
                "prompt": prompt,
                "steps": steps_results,
                "message": reply_msg,
            }
            if clarification:
                payload["clarification"] = clarification
            return jsonify(payload)

        # Short unrecognized answer (e.g. "3" when 2 options exist): re-ask instead of sending to LLM
        if data.get("clarification_reply") or (len(prompt.split()) <= 2 and len(prompt) <= 20):
            with _clarification_lock:
                _pending_clarification = pending
            reask = f"Please reply with 1-{len(options)}, an option name, or 'cancel'.\n{pending['question']}"
            return jsonify({
                "status": "NEEDS_CLARIFICATION",
                "prompt": prompt,
                "steps": [],
                "message": reask,
                "clarification": {
                    "agent": pending["agent"],
                    "question": pending["question"],
                    "options": options,
                },
            })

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
    steps_results, task_status, clarification = _execute_actions(actions)
    if clarification:
        message = clarification["question"]

    payload = {
        "status": task_status,
        "prompt": prompt,
        "steps": steps_results,
        "message": message
    }
    if clarification:
        payload["clarification"] = clarification
    return jsonify(payload)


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
