"""Administrator Status Detection, Registry, and UAC Elevation Dispatcher."""
from __future__ import annotations

import ctypes
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List

from config import ADMIN_IPC_DIR, BASE_DIR
from core.logger import log_audit
from core.state import emergency_stop
from modules.elevated_worker import ALLOWED_OPERATIONS

WORKER_SCRIPT = BASE_DIR / "modules" / "elevated_worker.py"


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def list_allowed_operations() -> List[Dict[str, Any]]:
    return [
        {"operation": op, "description": spec["description"], "timeout": spec["timeout"]}
        for op, spec in ALLOWED_OPERATIONS.items()
    ]


def run_elevated_operation(operation: str, timeout: int = 120) -> Dict[str, Any]:
    """Executes a strictly validated operation via Windows UAC elevation helper."""
    if emergency_stop.is_active():
        return {"ok": False, "error": "Emergency Stop is active. Administrator operations are blocked."}

    if operation not in ALLOWED_OPERATIONS:
        log_audit("admin_helper", f"rejected:{operation}", "blocked")
        return {"ok": False, "error": f"Operation '{operation}' is not permitted in the administrator registry."}

    job_id = str(uuid.uuid4())[:10]
    req_path = ADMIN_IPC_DIR / f"req_{job_id}.json"
    res_path = ADMIN_IPC_DIR / f"res_{job_id}.json"
    req_path.write_text(json.dumps({"id": job_id, "operation": operation}), encoding="utf-8")

    log_audit("admin_helper", f"launch_uac:{operation}", "pending", {"job_id": job_id})

    # If already running elevated, execute worker directly without unnecessary second UAC prompt
    if is_admin():
        proc = subprocess.run(
            [sys.executable, str(WORKER_SCRIPT), str(req_path), str(res_path)],
            capture_output=True,
            text=True,
            timeout=max(timeout, ALLOWED_OPERATIONS[operation]["timeout"]),
        )
        if res_path.exists():
            data = json.loads(res_path.read_text(encoding="utf-8"))
            log_audit("admin_helper", f"completed:{operation}", "ok" if data.get("ok") else "failed", data)
            return data
        return {"ok": False, "exit_code": proc.returncode, "error": proc.stderr or "Worker produced no output"}

    # Trigger genuine Windows UAC prompt via PowerShell Start-Process -Verb RunAs -Wait
    arg_list = f'"{WORKER_SCRIPT}" "{req_path}" "{res_path}"'
    ps_cmd = (
        f"Start-Process -FilePath '{sys.executable}' "
        f"-ArgumentList '{arg_list.replace(chr(39), chr(39)*2)}' "
        f"-Verb RunAs -Wait -WindowStyle Hidden"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=max(timeout, ALLOWED_OPERATIONS[operation]["timeout"]) + 30,
        )
        if proc.returncode != 0 and not res_path.exists():
            err = (proc.stderr or proc.stdout or "UAC elevation was cancelled or failed.").strip()
            log_audit("admin_helper", f"uac_cancelled:{operation}", "cancelled", {"error": err})
            return {"ok": False, "cancelled": True, "error": err}

        # Wait briefly for file flush
        for _ in range(10):
            if res_path.exists():
                break
            time.sleep(0.2)

        if not res_path.exists():
            return {"ok": False, "error": "Elevated worker exited without writing result file."}

        data = json.loads(res_path.read_text(encoding="utf-8"))
        log_audit("admin_helper", f"completed:{operation}", "ok" if data.get("ok") else "failed", {"exit_code": data.get("exit_code")})
        return data
    except subprocess.TimeoutExpired:
        log_audit("admin_helper", f"timeout:{operation}", "timeout")
        return {"ok": False, "error": f"Operation '{operation}' timed out."}
    except Exception as exc:
        log_audit("admin_helper", f"error:{operation}", "error", {"error": str(exc)})
        return {"ok": False, "error": str(exc)}
