"""Non-interactive supervisor for the interactive PATRIK agent."""
import json, os, subprocess, sys, time, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ["LOCALAPPDATA"]) / "PATRIK-AI"

def healthy():
    try:
        port = int(json.loads((DATA/"config.json").read_text(encoding="utf8"))["port"])
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                f"http://127.0.0.1:{port}/api/healthz", timeout=3) as response:
            status = json.load(response)
        return status.get("ok") and status.get("desktop_build") == "patrik-v8"
    except (OSError, ValueError, KeyError):
        return False

def run():
    DATA.mkdir(exist_ok=True,parents=True)
    path = DATA/"background.log"
    if path.exists() and path.stat().st_size > 4_000_000:
        path.replace(DATA/"background.previous.log")
    if healthy():
        return 0
    with path.open("ab", buffering=0) as log:
        proc=subprocess.Popen([str(Path(sys.executable).with_name("python.exe")), "-u",
            "app.py", "--no-browser"], cwd=ROOT, stdin=subprocess.DEVNULL,
            stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
        last=None
        while True:
            try:
                return int(proc.wait(timeout=20)!=0)
            except subprocess.TimeoutExpired:
                state=healthy()
                if state!=last:
                    log.write(f"{time.ctime()} health={state}\n".encode())
                    last=state

if __name__=="__main__":
    sys.exit(run())
