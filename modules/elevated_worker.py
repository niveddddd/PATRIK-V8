"""Separate UAC-Elevated Privileged Worker accepting ONLY validated predefined operations."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

# Strict allowlist of validated repair/maintenance commands.
# Never accepts arbitrary PowerShell, CMD, or security-disabling commands.
ALLOWED_OPERATIONS: Dict[str, Dict[str, Any]] = {
    "flush_dns": {
        "cmd": ["ipconfig", "/flushdns"],
        "timeout": 30,
        "description": "Flush Windows DNS resolver cache",
    },
    "winsock_reset": {
        "cmd": ["netsh", "winsock", "reset"],
        "timeout": 45,
        "description": "Reset Winsock catalog (restart may be required)",
    },
    "sfc_verify": {
        "cmd": ["sfc", "/verifyonly"],
        "timeout": 600,
        "description": "Verify Windows system file integrity (read-only)",
    },
    "sfc_scan": {
        "cmd": ["sfc", "/scannow"],
        "timeout": 900,
        "description": "Scan and repair protected Windows system files",
    },
    "dism_checkhealth": {
        "cmd": ["DISM", "/Online", "/Cleanup-Image", "/CheckHealth"],
        "timeout": 180,
        "description": "Check Windows component store health",
    },
    "dism_restorehealth": {
        "cmd": ["DISM", "/Online", "/Cleanup-Image", "/RestoreHealth"],
        "timeout": 900,
        "description": "Repair Windows component store image",
    },
    "chkdsk_scan": {
        "cmd": ["chkdsk", "C:", "/scan"],
        "timeout": 600,
        "description": "Online disk scan for NTFS errors on system drive",
    },
    "restart_audio_service": {
        "cmd": ["powershell", "-NoProfile", "-Command", "Restart-Service -Name Audiosrv -Force"],
        "timeout": 45,
        "description": "Restart Windows Audio service",
    },
    "restart_bluetooth_service": {
        "cmd": ["powershell", "-NoProfile", "-Command", "Restart-Service -Name bthserv -Force"],
        "timeout": 45,
        "description": "Restart Bluetooth Support service",
    },
    "restart_wuauserv": {
        "cmd": ["powershell", "-NoProfile", "-Command", "Restart-Service -Name wuauserv -Force"],
        "timeout": 45,
        "description": "Restart Windows Update service",
    },
    "defender_quick_scan": {
        "cmd": ["powershell", "-NoProfile", "-Command", "Start-MpScan -ScanType QuickScan"],
        "timeout": 600,
        "description": "Run Windows Defender Quick Scan",
    },
    "create_restore_point": {
        "cmd": [
            "powershell",
            "-NoProfile",
            "-Command",
            "Checkpoint-Computer -Description 'PATRIK-AI-PreRepair' -RestorePointType 'MODIFY_SETTINGS'",
        ],
        "timeout": 120,
        "description": "Create Windows System Restore point",
    },
    "network_adapter_reset": {
        "cmd": ["netsh", "int", "ip", "reset"],
        "timeout": 45,
        "description": "Reset TCP/IP stack",
    },
}


def execute_request_file(req_path: Path, res_path: Path) -> int:
    try:
        req = json.loads(req_path.read_text(encoding="utf-8"))
        op = str(req.get("operation", ""))
        if op not in ALLOWED_OPERATIONS:
            res = {"ok": False, "exit_code": 2, "error": f"Operation '{op}' is not in the validated registry."}
            res_path.write_text(json.dumps(res, indent=2), encoding="utf-8")
            return 2

        spec = ALLOWED_OPERATIONS[op]
        cmd: List[str] = spec["cmd"]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=spec["timeout"],
        )
        res = {
            "ok": proc.returncode == 0,
            "operation": op,
            "exit_code": proc.returncode,
            "stdout": (proc.stdout or "")[-15000:],
            "stderr": (proc.stderr or "")[-5000:],
        }
        res_path.write_text(json.dumps(res, indent=2), encoding="utf-8")
        return proc.returncode
    except Exception as exc:
        res_path.write_text(json.dumps({"ok": False, "exit_code": 1, "error": str(exc)}, indent=2), encoding="utf-8")
        return 1


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(2)
    sys.exit(execute_request_file(Path(sys.argv[1]), Path(sys.argv[2])))
