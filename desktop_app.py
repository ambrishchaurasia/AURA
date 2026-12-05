"""Native Windows desktop wrapper for AURA using PyWebView + automatic voice control."""
import os
import pathlib
import socket
import subprocess
import sys
import threading
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

HOST = "127.0.0.1"
DEFAULT_PORT = 5000


def _port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


def _start_backend(port: int):
    from automation.api import app
    app.run(host=HOST, port=port, debug=False, use_reloader=False)


def _start_voice():
    py = pathlib.Path(sys.executable)
    if py.name.lower() == "pythonw.exe" and py.with_name("python.exe").exists():
        py = py.with_name("python.exe")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    log_dir = pathlib.Path(os.environ.get("AURA_DATA_DIR") or pathlib.Path(os.environ.get("LOCALAPPDATA", ".")) / "AURA")
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = open(log_dir / "voice.log", "a", encoding="utf-8", buffering=1)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    return subprocess.Popen(
        [str(py), "-m", "automation.mcp.voice"],
        cwd=str(ROOT),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        creationflags=flags,
    )


def main():
    os.environ.setdefault("AURA_API_TOKEN", "aura-demo")
    port = _free_port() if _port_open(HOST, DEFAULT_PORT) else DEFAULT_PORT
    url = f"http://{HOST}:{port}"

    t = threading.Thread(target=_start_backend, args=(port,), daemon=True)
    t.start()
    for _ in range(50):
        try:
            urllib.request.urlopen(url, timeout=0.5).close()
            break
        except Exception:
            time.sleep(0.1)

    voice_proc = _start_voice()
    try:
        import webview
        webview.create_window(
            "AURA",
            url,
            width=1280,
            height=820,
            min_size=(880, 600),
        )
        webview.start()
    finally:
        if voice_proc is not None and voice_proc.poll() is None:
            voice_proc.terminate()


if __name__ == "__main__":
    main()
