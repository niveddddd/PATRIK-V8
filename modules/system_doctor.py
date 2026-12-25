"""Autonomous System Doctor: Diagnostics, Root-Cause Investigation, Repair Lifecycle & Verification."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from config import load_config
from core.logger import log_audit
from core.memory import memory
from core.permissions import permission_manager
from modules.admin_helper import is_admin, run_elevated_operation
from modules.performance import performance_monitor
from modules.wifi_sense import wifi_sense


def _ps_json(script: str, timeout: int = 12) -> Any:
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


class SystemDoctor:
    """Runs authentic Windows diagnostics, root-cause investigation, and 12-step verified repair workflows."""

    REPAIR_CATALOG: Dict[str, Dict[str, Any]] = {
        "clean_temp_files": {
            "title": "Clean Excessive User Temporary Files",
            "level": 3,
            "risk": "low",
            "admin_required": False,
            "rollback": "Removed temporary files cannot be restored; only stale user TEMP files older than 24 hours are targeted.",
            "restart_required": False,
            "description": "Clears stale temporary files in user %TEMP% directory.",
        },
        "flush_dns": {
            "title": "Flush Windows DNS Resolver Cache",
            "level": 4,
            "risk": "low",
            "admin_required": True,
            "rollback": "DNS cache repopulates automatically on next lookup.",
            "restart_required": False,
            "description": "Clears stale DNS records causing name resolution errors (requires elevation).",
        },
        "sfc_verify": {
            "title": "Verify Windows System Files (Read-Only SFC)",
            "level": 4,
            "risk": "low",
            "admin_required": True,
            "rollback": "Read-only verification makes no file changes.",
            "restart_required": False,
            "description": "Runs sfc /verifyonly via elevated helper.",
        },
        "sfc_scan": {
            "title": "Repair Corrupted Windows System Files (SFC /scannow)",
            "level": 4,
            "risk": "medium",
            "admin_required": True,
            "rollback": "Creates a System Restore point prior to repair when supported.",
            "restart_required": True,
            "description": "Scans and repairs corrupted protected Windows system files.",
        },
        "dism_checkhealth": {
            "title": "Check Windows Component Store Health (DISM)",
            "level": 4,
            "risk": "low",
            "admin_required": True,
            "rollback": "Read-only component store check.",
            "restart_required": False,
            "description": "Runs DISM /Online /Cleanup-Image /CheckHealth.",
        },
        "dism_restorehealth": {
            "title": "Repair Windows Component Store (DISM RestoreHealth)",
            "level": 4,
            "risk": "medium",
            "admin_required": True,
            "rollback": "System Restore point recommended before DISM repair.",
            "restart_required": True,
            "description": "Repairs Windows servicing component store using DISM.",
        },
        "chkdsk_scan": {
            "title": "Online Disk Health Scan (CHKDSK /scan)",
            "level": 4,
            "risk": "low",
            "admin_required": True,
            "rollback": "Online scan inspects NTFS metadata without offline lock.",
            "restart_required": False,
            "description": "Scans C: volume online for filesystem errors.",
        },
        "restart_audio_service": {
            "title": "Restart Windows Audio Service",
            "level": 4,
            "risk": "low",
            "admin_required": True,
            "rollback": "Service restarts automatically; brief audio pause occurs.",
            "restart_required": False,
            "description": "Restarts Audiosrv to recover unresponsive sound output.",
        },
        "restart_bluetooth_service": {
            "title": "Restart Bluetooth Support Service",
            "level": 4,
            "risk": "low",
            "admin_required": True,
            "rollback": "Bluetooth devices reconnect automatically.",
            "restart_required": False,
            "description": "Restarts bthserv to resolve Bluetooth adapter stalls.",
        },
        "restart_wuauserv": {
            "title": "Restart Windows Update Service",
            "level": 4,
            "risk": "low",
            "admin_required": True,
            "rollback": "Safe service restart; pending update check resumes.",
            "restart_required": False,
            "description": "Restarts wuauserv when Windows Update hangs.",
        },
        "network_adapter_reset": {
            "title": "Reset Winsock & TCP/IP Network Stack",
            "level": 4,
            "risk": "medium",
            "admin_required": True,
            "rollback": "Network adapters reinitialize with DHCP defaults.",
            "restart_required": True,
            "description": "Runs netsh int ip reset and winsock reset for broken connectivity.",
        },
    }

    def run_diagnostics(self) -> Dict[str, Any]:
        """Collects genuine Windows diagnostic evidence and performs root-cause correlation."""
        snap = performance_monitor.snapshot(include_battery_health=True, include_top_processes=True)
        net = wifi_sense.diagnostics()
        top_procs = snap.get("top_ram_processes") or performance_monitor.top_processes(10)

        # Single combined PowerShell query for faster Windows telemetry
        ps_bundle = _ps_json(
            "@{ "
            "sysErr = @(Get-WinEvent -FilterHashtable @{LogName='System'; Level=2} -MaxEvents 10 -ErrorAction SilentlyContinue | Select-Object TimeCreated, Id, ProviderName, Message); "
            "appErr = @(Get-WinEvent -FilterHashtable @{LogName='Application'; Level=2} -MaxEvents 10 -ErrorAction SilentlyContinue | Select-Object TimeCreated, Id, ProviderName, Message); "
            "wuErr = @(Get-WinEvent -FilterHashtable @{LogName='Microsoft-Windows-WindowsUpdateClient/Operational'; Level=2} -MaxEvents 5 -ErrorAction SilentlyContinue | Select-Object TimeCreated, Id, Message); "
            "stoppedSvc = @(Get-CimInstance Win32_Service -Filter \"StartMode='Auto' AND State!='Running'\" | Select-Object Name, DisplayName, State, ExitCode | Select-Object -First 15); "
            "drvErr = @(Get-CimInstance Win32_PnPEntity -Filter \"ConfigManagerErrorCode != 0\" | Select-Object Name, ConfigManagerErrorCode, Status | Select-Object -First 15); "
            "disks = @(Get-PhysicalDisk -ErrorAction SilentlyContinue | Select-Object FriendlyName, MediaType, HealthStatus, OperationalStatus, Size); "
            "audioSvc = @(Get-Service -Name Audiosrv,AudioEndpointBuilder -ErrorAction SilentlyContinue | Select-Object Name, Status); "
            "btSvc = @(Get-Service -Name bthserv -ErrorAction SilentlyContinue | Select-Object Name, Status); "
            "wuSvc = @(Get-Service -Name wuauserv -ErrorAction SilentlyContinue | Select-Object Name, Status) "
            "}",
            timeout=16,
        )
        bundle = ps_bundle[0] if ps_bundle else {}
        system_errors = bundle.get("sysErr") or []
        app_crashes = bundle.get("appErr") or []
        wu_errors = bundle.get("wuErr") or []
        stopped_auto_services = bundle.get("stoppedSvc") or []
        driver_errors = bundle.get("drvErr") or []
        physical_disks = bundle.get("disks") or []
        audio_svc = bundle.get("audioSvc") or []
        bt_svc = bundle.get("btSvc") or []
        wu_svc = bundle.get("wuSvc") or []

        minidump_dir = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Minidump"
        crash_dumps: List[str] = []
        if minidump_dir.exists():
            try:
                crash_dumps = [f.name for f in sorted(minidump_dir.glob("*.dmp"), key=lambda x: x.stat().st_mtime, reverse=True)[:10]]
            except Exception:
                pass

        temp_dir = Path(os.environ.get("TEMP", ""))
        temp_mb = 0.0
        temp_files = 0
        if temp_dir.exists():
            for root, _dirs, files in os.walk(temp_dir):
                for fn in files:
                    temp_files += 1
                    try:
                        temp_mb += (Path(root) / fn).stat().st_size / (1024 ** 2)
                    except Exception:
                        pass
                if temp_files > 4000:
                    break

        findings: List[Dict[str, Any]] = []
        ram = snap["memory"]
        top_ram_str = ", ".join(f"{p['name']} ({p['ram_mb']} MB)" for p in top_procs[:4])
        if ram["ram_pct"] >= 75:
            sev = "warning" if ram["ram_pct"] >= 85 else "info"
            ollama_procs = [p for p in top_procs if "ollama" in (p.get("name") or "").lower()]
            extra_cause = f" Local AI runner ({ollama_procs[0]['name']} at {ollama_procs[0]['ram_mb']} MB) is also resident." if ollama_procs else ""
            findings.append({
                "id": "ram_pressure",
                "severity": sev,
                "problem": f"Memory usage is {ram['ram_pct']}% ({ram['ram_used_gb']} GB used of {ram['ram_total_gb']} GB; {ram['ram_available_gb']} GB free)",
                "probable_cause": f"Top RAM consumers right now: {top_ram_str}.{extra_cause}",
                "recommendation": "Close unused browser tabs or heavy background apps in Windows Control (approval required before closing any process).",
                "permission_required": False,
                "recommended_action": None,
            })

        if snap["cpu"]["usage_pct"] >= 80:
            top_cpu = sorted(top_procs, key=lambda x: x["cpu_pct"], reverse=True)[:3]
            findings.append({
                "id": "high_cpu",
                "severity": "warning",
                "problem": f"High CPU load ({snap['cpu']['usage_pct']}%)",
                "probable_cause": "Busiest processes: " + ", ".join(f"{p['name']} ({p['cpu_pct']}%)" for p in top_cpu),
                "recommendation": "Wait for background tasks to finish or inspect running apps in Performance Monitor.",
                "permission_required": False,
                "recommended_action": None,
            })

        if snap["primary_disk"] and snap["primary_disk"]["free_gb"] < 20:
            findings.append({
                "id": "low_disk",
                "severity": "critical" if snap["primary_disk"]["free_gb"] < 8 else "warning",
                "problem": f"Low free space on {snap['primary_disk']['mount']} ({snap['primary_disk']['free_gb']} GB free of {snap['primary_disk']['total_gb']} GB)",
                "probable_cause": "Large temporary files, downloads, or cached artifacts.",
                "recommendation": "Run 'clean_temp_files' to remove stale temporary files older than 24 hours.",
                "permission_required": True,
                "recommended_action": "clean_temp_files",
            })

        if temp_mb > 400:
            findings.append({
                "id": "temp_bloat",
                "severity": "info",
                "problem": f"Temporary folder size is {round(temp_mb, 1)} MB ({temp_files}+ files)",
                "probable_cause": "Accumulated installer and application temp files.",
                "recommendation": "Safe to clean stale temp files older than 24 hours via System Doctor -> clean_temp_files.",
                "permission_required": True,
                "recommended_action": "clean_temp_files",
            })

        if not net.get("dns_ok") or not net.get("internet_ok") or net.get("issues"):
            findings.append({
                "id": "network_issue",
                "severity": "critical" if not net.get("internet_ok") else "warning",
                "problem": "; ".join(net.get("issues") or ["DNS resolution or internet connectivity check failed"]),
                "probable_cause": "Stale DNS cache, weak Wi-Fi signal, or ISP/gateway delay.",
                "recommendation": "Run 'flush_dns' (requires Admin UAC approval) or inspect Wi-Fi Sense.",
                "permission_required": True,
                "recommended_action": "flush_dns",
            })

        bat_h = snap["battery"].get("health") or {}
        if bat_h.get("available") and (bat_h.get("health_pct") or 100) < 75:
            findings.append({
                "id": "battery_wear",
                "severity": "warning",
                "problem": f"Battery health has declined to {bat_h['health_pct']}% ({bat_h.get('wear_pct')}% wear, {bat_h.get('cycle_count')} cycles)",
                "probable_cause": "Normal lithium-ion cell aging over charge cycles.",
                "recommendation": "Enable Lenovo Vantage Conservation Mode (80% charge cap) when plugged in.",
                "permission_required": False,
                "recommended_action": None,
            })

        if driver_errors:
            names = ", ".join(str(d.get("Name", "Device")) for d in driver_errors[:3])
            findings.append({
                "id": "driver_errors",
                "severity": "warning",
                "problem": f"{len(driver_errors)} Windows device(s) report PnP error codes ({names})",
                "probable_cause": "Disabled device or faulty/outdated driver.",
                "recommendation": "Inspect Device Manager or update drivers for the flagged hardware.",
                "permission_required": False,
                "recommended_action": None,
            })

        for s in audio_svc:
            if str(s.get("Status")) not in ("4", "Running"):
                findings.append({
                    "id": "audio_stopped",
                    "severity": "warning",
                    "problem": f"Audio service {s.get('Name')} is not running",
                    "probable_cause": "Windows Audio service stopped unexpectedly.",
                    "recommendation": "Restart Windows Audio Service (requires UAC Admin approval).",
                    "permission_required": True,
                    "recommended_action": "restart_audio_service",
                })

        if wu_errors:
            findings.append({
                "id": "windows_update_errors",
                "severity": "warning",
                "problem": f"{len(wu_errors)} recent Windows Update client error(s) detected",
                "probable_cause": "Stalled Windows Update component or network interruption.",
                "recommendation": "Restart Windows Update service (restart_wuauserv) or verify system files (sfc_verify).",
                "permission_required": True,
                "recommended_action": "restart_wuauserv",
            })

        if system_errors:
            providers = sorted({str(e.get("ProviderName", "Unknown")) for e in system_errors[:6]})
            findings.append({
                "id": "event_log_errors",
                "severity": "info",
                "problem": f"{len(system_errors)} recent Error event(s) in Windows System log (sources: {', '.join(providers[:4])})",
                "probable_cause": "Transient service, driver, or power events recorded by Windows.",
                "recommendation": "If experiencing instability, run read-only system file check 'sfc_verify' (requires UAC Admin approval).",
                "permission_required": True,
                "recommended_action": "sfc_verify",
            })

        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "is_admin": is_admin(),
            "doctor_mode": load_config().doctor_mode,
            "checked": [
                "CPU & GPU thermals/utilization",
                "RAM & top memory-consuming processes",
                "Disk space, live disk I/O & SSD SMART health",
                "Battery capacity, wear & cycle count",
                "Wi-Fi signal, gateway, DNS & internet latency",
                "Windows System, Application & Windows Update event logs",
                "Automatic services, audio/Bluetooth & PnP drivers",
                "Temp folder bloat & crash minidumps",
            ],
            "findings": findings,
            "evidence": {
                "system_errors": system_errors,
                "app_crashes": app_crashes,
                "windows_update_errors": wu_errors,
                "stopped_auto_services": stopped_auto_services,
                "driver_errors": driver_errors,
                "physical_disks": physical_disks,
                "crash_dumps": crash_dumps,
                "temp_size_mb": round(temp_mb, 1),
                "temp_files_scanned": temp_files,
                "top_processes": top_procs,
                "services": {"audio": audio_svc, "bluetooth": bt_svc, "windows_update": wu_svc},
                "network": net,
                "performance": snap,
            },
        }

    def _clean_temp_files(self) -> Dict[str, Any]:
        temp_dir = Path(os.environ.get("TEMP", ""))
        if not temp_dir.exists():
            return {"ok": False, "error": "TEMP directory not found."}
        deleted = 0
        freed_bytes = 0
        skipped = 0
        now_ts = datetime.now().timestamp()
        for item in temp_dir.iterdir():
            try:
                age_hours = (now_ts - item.stat().st_mtime) / 3600.0
                if age_hours < 24:
                    skipped += 1
                    continue
                if item.is_file():
                    sz = item.stat().st_size
                    item.unlink()
                    deleted += 1
                    freed_bytes += sz
                elif item.is_dir():
                    sz = sum(f.stat().st_size for f in item.rglob("*") if f.is_file())
                    shutil.rmtree(item, ignore_errors=False)
                    deleted += 1
                    freed_bytes += sz
            except Exception:
                skipped += 1
        return {
            "ok": True,
            "exit_code": 0,
            "deleted_items": deleted,
            "skipped_in_use_or_recent": skipped,
            "freed_mb": round(freed_bytes / (1024 ** 2), 2),
        }

    def _verify_repair(self, repair_id: str, before: Dict[str, Any], exec_res: Dict[str, Any]) -> Dict[str, Any]:
        after = performance_monitor.snapshot(include_battery_health=False)
        stdout_low = str(exec_res.get("stdout", "")).lower()

        if repair_id == "flush_dns":
            net = wifi_sense.diagnostics()
            return {"verified": bool(net.get("dns_ok")) and bool(exec_res.get("ok")), "check": "Elevated DNS flush + live DNS lookup", "dns_ok": net.get("dns_ok"), "internet_ok": net.get("internet_ok")}
        if repair_id == "clean_temp_files":
            before_free = (before.get("primary_disk") or {}).get("free_gb", 0)
            after_free = (after.get("primary_disk") or {}).get("free_gb", 0)
            return {"verified": bool(exec_res.get("ok")), "check": "Disk free space & deleted count", "deleted_items": exec_res.get("deleted_items", 0), "freed_mb": exec_res.get("freed_mb", 0), "before_free_gb": before_free, "after_free_gb": after_free}
        if repair_id in ("sfc_verify", "sfc_scan"):
            clean = "did not find any integrity violations" in stdout_low or "successfully repaired" in stdout_low
            return {"verified": bool(exec_res.get("ok")) and clean, "check": "SFC output analysis", "summary": (exec_res.get("stdout") or "")[-400:]}
        if repair_id in ("dism_checkhealth", "dism_restorehealth"):
            clean = "no component store corruption detected" in stdout_low or "restore operation completed successfully" in stdout_low
            return {"verified": bool(exec_res.get("ok")) and clean, "check": "DISM output analysis", "summary": (exec_res.get("stdout") or "")[-400:]}
        if repair_id == "chkdsk_scan":
            clean = "found no problems" in stdout_low or "no further action is required" in stdout_low
            return {"verified": bool(exec_res.get("ok")) and clean, "check": "CHKDSK online scan output", "summary": (exec_res.get("stdout") or "")[-400:]}
        if repair_id == "restart_audio_service":
            svc = _ps_json("Get-Service -Name Audiosrv | Select-Object Name, Status")
            running = any(str(s.get("Status")) in ("4", "Running") for s in svc)
            return {"verified": running, "check": "Audiosrv service state", "service": svc}
        if repair_id == "restart_bluetooth_service":
            svc = _ps_json("Get-Service -Name bthserv | Select-Object Name, Status")
            running = any(str(s.get("Status")) in ("4", "Running") for s in svc)
            return {"verified": running, "check": "bthserv service state", "service": svc}
        if repair_id == "restart_wuauserv":
            svc = _ps_json("Get-Service -Name wuauserv | Select-Object Name, Status")
            running = any(str(s.get("Status")) in ("4", "Running") for s in svc)
            return {"verified": running, "check": "wuauserv service state", "service": svc}
        if repair_id == "network_adapter_reset":
            net = wifi_sense.diagnostics()
            return {"verified": bool(net.get("internet_ok")), "check": "Network connectivity check", "net": net}
        return {"verified": bool(exec_res.get("ok")), "check": "Exit status verified"}

    def execute_repair(self, repair_id: str, auto_requested: bool = False) -> Dict[str, Any]:
        """Executes or queues authorization for a structured 12-step repair workflow."""
        if repair_id not in self.REPAIR_CATALOG:
            return {"ok": False, "error": f"Unknown repair workflow '{repair_id}'. Valid options: {', '.join(self.REPAIR_CATALOG)}"}

        spec = self.REPAIR_CATALOG[repair_id]
        level = spec["level"]
        risk = spec["risk"]

        def _run_lifecycle() -> Dict[str, Any]:
            report_id = str(uuid.uuid4())[:10]
            detected_at = datetime.now(timezone.utc).isoformat()
            before_snap = performance_monitor.snapshot(include_battery_health=False)

            restore_note = "Not required for low-risk action"
            if level == 4 and risk in ("medium", "high"):
                rp = run_elevated_operation("create_restore_point", timeout=120)
                restore_note = "System restore point created" if rp.get("ok") else f"Restore point skipped/unavailable: {rp.get('error', '')}"

            if repair_id == "clean_temp_files":
                exec_res = self._clean_temp_files()
            else:
                exec_res = run_elevated_operation(repair_id)

            verification = self._verify_repair(repair_id, before_snap, exec_res)
            after_snap = performance_monitor.snapshot(include_battery_health=False)

            if not exec_res.get("ok"):
                status = "unresolved"
            elif verification.get("verified"):
                status = "fixed"
            else:
                status = "partially_fixed"

            report = {
                "id": report_id,
                "repair_id": repair_id,
                "problem_detected": spec["title"],
                "detection_time": detected_at,
                "severity": risk,
                "status": status,
                "diagnostic_evidence": {"before": before_snap},
                "probable_cause": spec["description"],
                "recommended_solution": spec["title"],
                "actions_performed": [spec["title"], restore_note],
                "command_output": exec_res,
                "before_readings": {
                    "ram_pct": before_snap["memory"]["ram_pct"],
                    "free_gb": (before_snap.get("primary_disk") or {}).get("free_gb"),
                },
                "after_readings": {
                    "ram_pct": after_snap["memory"]["ram_pct"],
                    "free_gb": (after_snap.get("primary_disk") or {}).get("free_gb"),
                },
                "verification_results": verification,
                "remaining_problems": [] if status == "fixed" else [exec_res.get("error") or "Verification indicated residual issue."],
                "rollback_information": spec["rollback"],
                "restart_required": spec["restart_required"],
            }
            memory.save_repair_report(report)
            log_audit("system_doctor", f"repair:{repair_id}", status, {"report_id": report_id})
            return {"ok": status in ("fixed", "partially_fixed"), "report": report}

        if permission_manager.requires_approval(repair_id, level, risk):
            req = permission_manager.request_approval(
                action_name=repair_id,
                level=level,
                risk=risk,
                summary=f"{spec['title']} — {spec['description']}",
                params={"repair_id": repair_id, "admin_required": spec["admin_required"]},
                executor_fn=_run_lifecycle,
            )
            return {
                "ok": True,
                "requires_approval": True,
                "approval_request": req,
                "message": f"Authorization required ({spec['title']}). Approve in Administrator Permissions or Notifications.",
            }

        return _run_lifecycle()


system_doctor = SystemDoctor()
