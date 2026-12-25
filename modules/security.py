"""Defensive Security Center: Windows Defender, Firewall, USB, Connections & Audit."""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import psutil

from core.logger import log_audit
from core.memory import memory
from modules.admin_helper import run_elevated_operation
from core.permissions import permission_manager


def _ps_json(script: str, timeout: int = 10) -> Any:
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", f"{script} | ConvertTo-Json -Depth 3 -Compress"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout)
            return data if isinstance(data, list) else [data]
    except Exception:
        pass
    return []


class SecurityCenter:
    def overview(self) -> Dict[str, Any]:
        defender = _ps_json(
            "Get-MpComputerStatus -ErrorAction SilentlyContinue | "
            "Select-Object AntivirusEnabled, RealTimeProtectionEnabled, AntispywareEnabled, QuickScanAge, FullScanAge, AntivirusSignatureVersion"
        )
        firewall = _ps_json(
            "Get-NetFirewallProfile -ErrorAction SilentlyContinue | Select-Object Name, Enabled, DefaultInboundAction, DefaultOutboundAction"
        )
        usb_devices = _ps_json(
            "Get-PnpDevice -Class USB -Status OK -ErrorAction SilentlyContinue | Select-Object FriendlyName, InstanceId | Select-Object -First 20"
        )
        startup = _ps_json(
            "Get-CimInstance Win32_StartupCommand | Select-Object Name, Command, User | Select-Object -First 25"
        )
        login_events = _ps_json(
            "Get-WinEvent -FilterHashtable @{LogName='Security'; Id=4624} -MaxEvents 10 -ErrorAction SilentlyContinue | Select-Object TimeCreated, Id, Message"
        )

        # Active external network connections
        connections: List[Dict[str, Any]] = []
        proc_names: Dict[int, str] = {}
        for p in psutil.process_iter(["pid", "name"]):
            try:
                proc_names[p.info["pid"]] = p.info["name"] or ""
            except Exception:
                pass

        try:
            for c in psutil.net_connections(kind="inet"):
                if c.raddr and c.status == "ESTABLISHED":
                    connections.append({
                        "pid": c.pid,
                        "process": proc_names.get(c.pid or -1, "unknown"),
                        "local": f"{c.laddr.ip}:{c.laddr.port}",
                        "remote": f"{c.raddr.ip}:{c.raddr.port}",
                    })
        except Exception:
            pass

        # Anomaly heuristics (never falsely classify as malware or auto-delete)
        flagged_processes: List[Dict[str, Any]] = []
        for p in psutil.process_iter(["pid", "name", "exe", "cpu_percent", "memory_info"]):
            try:
                info = p.info
                exe = info.get("exe") or ""
                mem_mb = round((info["memory_info"].rss if info["memory_info"] else 0) / (1024 ** 2), 1)
                reasons = []
                if exe and ("\\temp\\" in exe.lower() or "\\appdata\\local\\temp\\" in exe.lower()):
                    reasons.append("Running from Temp directory")
                if mem_mb > 2500:
                    reasons.append(f"Very high memory usage ({mem_mb} MB)")
                if reasons:
                    flagged_processes.append({
                        "pid": info["pid"],
                        "name": info["name"],
                        "exe": exe,
                        "ram_mb": mem_mb,
                        "review_reason": "; ".join(reasons),
                        "classification": "Needs User Review (not confirmed malware)",
                    })
            except Exception:
                continue

        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "defender": defender[0] if defender else {"available": False, "note": "Defender status query unavailable"},
            "firewall": firewall,
            "usb_devices": usb_devices,
            "startup_apps": startup,
            "connections": connections[:40],
            "flagged_processes": flagged_processes[:20],
            "login_events": login_events if login_events else [{"note": "Security log requires elevated privileges to read Event 4624."}],
            "security_events": memory.list_security_events(30),
            "devices": memory.list_devices(),
            "permission_history": memory.list_permission_logs(30),
        }

    def trigger_defender_quick_scan(self) -> Dict[str, Any]:
        req = permission_manager.request_approval(
            action_name="defender_quick_scan",
            level=4,
            risk="low",
            summary="Run an authorized Windows Defender Quick Scan via elevated helper.",
            params={"scan_type": "QuickScan"},
            executor_fn=lambda: run_elevated_operation("defender_quick_scan"),
        )
        log_audit("security", "defender_quick_scan_requested", "pending", {"id": req["id"]})
        return {"ok": True, "requires_approval": True, "approval_request": req}


security_center = SecurityCenter()
