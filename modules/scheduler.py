"""Automation & Scheduling Center powered by APScheduler with Conflict Locks."""
from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from config import load_config
from core.logger import log_audit, logger
from core.memory import memory
from core.state import emergency_stop
from modules.notifications import notifications
from modules.performance import performance_monitor
from modules.system_doctor import system_doctor
from modules.wifi_sense import wifi_sense
from modules.windows_control import launch_application


class AutomationCenter:
    def __init__(self) -> None:
        self._scheduler = BackgroundScheduler(
            job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 120}
        )
        self._maint_lock = threading.Lock()
        self._started = False
        emergency_stop.register_callback(lambda _r: self.pause_all())

    def start(self) -> None:
        if self._started:
            return
        self._ensure_default_jobs()
        self._scheduler.start()
        self._started = True
        self._sync_jobs_from_db()

    def shutdown(self) -> None:
        if self._started:
            self._scheduler.shutdown(wait=False)
            self._started = False

    def pause_all(self) -> None:
        if self._started:
            try:
                self._scheduler.pause()
            except Exception:
                pass

    def resume_all(self) -> None:
        if self._started and not emergency_stop.is_active():
            try:
                self._scheduler.resume()
            except Exception:
                pass

    def _ensure_default_jobs(self) -> None:
        existing = {s["id"] for s in memory.list_schedules()}
        defaults = [
            ("sys_health_watch", "Continuous Health Threshold Check", "health_watch", "interval:60", True, {}),
            ("daily_diagnostics", "Daily System Health Diagnostics", "diagnostics", "cron:0 10 * * *", True, {}),
            ("network_watch", "Scheduled Network Diagnostics", "network_check", "interval:300", True, {}),
            ("battery_check", "Battery Health Report Refresh", "battery_check", "interval:3600", True, {}),
        ]
        for tid, name, jtype, spec, enabled, params in defaults:
            if tid not in existing:
                memory.upsert_schedule(tid, name, jtype, spec, enabled, params)

    def _sync_jobs_from_db(self) -> None:
        if not self._started:
            return
        for job in list(self._scheduler.get_jobs()):
            self._scheduler.remove_job(job.id)
        for row in memory.list_schedules():
            if not row["enabled"]:
                continue
            spec = row["cron_or_interval"]
            try:
                if spec.startswith("interval:"):
                    secs = max(15, int(spec.split(":", 1)[1]))
                    trigger = IntervalTrigger(seconds=secs)
                elif spec.startswith("cron:"):
                    trigger = CronTrigger.from_crontab(spec.split(":", 1)[1].strip())
                else:
                    continue
                self._scheduler.add_job(
                    self._run_job,
                    trigger=trigger,
                    id=row["id"],
                    args=[row["id"]],
                    replace_existing=True,
                )
            except Exception as exc:
                logger.warning("Failed scheduling %s: %s", row["id"], exc)

    def _run_job(self, task_id: str) -> Dict[str, Any]:
        if emergency_stop.is_active():
            return {"ok": False, "skipped": "Emergency Stop active"}

        row = next((s for s in memory.list_schedules() if s["id"] == task_id), None)
        if not row:
            return {"ok": False, "error": "Task not found"}

        jtype = row["job_type"]
        params = row.get("params", {})

        # Prevent conflicting maintenance jobs simultaneously
        if jtype in ("diagnostics", "repair") and not self._maint_lock.acquire(blocking=False):
            memory.record_schedule_run(task_id, "skipped_conflict", "Another maintenance job is already running.")
            return {"ok": False, "skipped": "maintenance_conflict"}

        try:
            cfg = load_config()
            output = ""
            if jtype == "health_watch":
                snap = performance_monitor.snapshot()
                memory.record_health({
                    "cpu_pct": snap["cpu"]["usage_pct"],
                    "ram_pct": snap["memory"]["ram_pct"],
                    "disk_pct": (snap.get("primary_disk") or {}).get("used_pct"),
                    "gpu_pct": snap["gpu"].get("usage_pct"),
                    "gpu_temp": snap["gpu"].get("temp_c"),
                    "cpu_temp": snap["cpu"].get("temp_c"),
                    "battery_pct": snap["battery"].get("percent"),
                    "net_rx_kbps": snap["network_io"]["rx_kbps"],
                    "net_tx_kbps": snap["network_io"]["tx_kbps"],
                })
                alerts = []
                if snap["cpu"]["usage_pct"] >= cfg.cpu_alert_threshold:
                    alerts.append(f"High CPU ({snap['cpu']['usage_pct']}%)")
                if snap["memory"]["ram_pct"] >= cfg.ram_alert_threshold:
                    alerts.append(f"High RAM ({snap['memory']['ram_pct']}%)")
                if snap["primary_disk"] and snap["primary_disk"]["free_gb"] <= cfg.disk_low_gb_threshold:
                    alerts.append(f"Low disk ({snap['primary_disk']['free_gb']} GB free)")
                if snap["battery"].get("present") and not snap["battery"].get("plugged_in") and (snap["battery"].get("percent") or 100) <= cfg.battery_low_threshold:
                    alerts.append(f"Low battery ({snap['battery']['percent']}%)")
                if alerts:
                    notifications.send("System Health Alert", "; ".join(alerts), priority="warning", source="scheduler")
                output = f"CPU {snap['cpu']['usage_pct']}%, RAM {snap['memory']['ram_pct']}%"

            elif jtype == "diagnostics":
                diag = system_doctor.run_diagnostics()
                crit = [f for f in diag["findings"] if f["severity"] in ("critical", "warning")]
                output = f"{len(diag['findings'])} finding(s), {len(crit)} warning/critical."
                if crit:
                    notifications.send("System Doctor Report", output, priority="warning", source="system_doctor")

            elif jtype == "network_check":
                net = wifi_sense.diagnostics()
                output = f"Status={net['status']}, Internet={net['internet_ok']}, DNS={net['dns_ok']}"
                if net["status"] != "healthy":
                    notifications.send("Network Alert", "; ".join(net.get("issues", [])) or output, priority="warning", source="wifi_sense")

            elif jtype == "battery_check":
                bh = performance_monitor.get_battery_health(force_refresh=True)
                output = f"Battery health: {bh.get('health_pct', 'Unavailable')}%"

            elif jtype == "reminder":
                msg = params.get("message", row["name"])
                notifications.send("PATRIK Reminder", msg, priority="info", source="reminder")
                output = f"Reminder delivered: {msg}"

            elif jtype == "launch_app":
                app_name = params.get("app_name", "")
                res = launch_application(app_name)
                output = f"Launch {app_name}: {res.get('ok')}"
                if not res.get("ok"):
                    memory.record_schedule_run(task_id, "failed", output)
                    return {"ok": False, "error": output}
            else:
                memory.record_schedule_run(task_id, "failed", "Unsupported job type")
                return {"ok": False, "error": "Unsupported job type"}

            memory.record_schedule_run(task_id, "ok", output)
            return {"ok": True, "output": output}
        except Exception as exc:
            memory.record_schedule_run(task_id, "failed", str(exc))
            notifications.send("Scheduled Task Failed", f"{row['name']}: {exc}", priority="warning", source="scheduler")
            return {"ok": False, "error": str(exc)}
        finally:
            if jtype in ("diagnostics", "repair"):
                try:
                    self._maint_lock.release()
                except Exception:
                    pass

    def create_or_update(self, name: str, job_type: str, spec: str, enabled: bool = True, params: Dict[str, Any] | None = None, task_id: str | None = None) -> Dict[str, Any]:
        tid = task_id or f"job_{str(uuid.uuid4())[:8]}"
        memory.upsert_schedule(tid, name, job_type, spec, enabled, params or {})
        self._sync_jobs_from_db()
        log_audit("scheduler", f"upsert:{tid}", "ok", {"name": name, "spec": spec})
        return {"ok": True, "id": tid}

    def toggle(self, task_id: str, enabled: bool) -> Dict[str, Any]:
        row = next((s for s in memory.list_schedules() if s["id"] == task_id), None)
        if not row:
            return {"ok": False, "error": "Schedule not found"}
        memory.upsert_schedule(task_id, row["name"], row["job_type"], row["cron_or_interval"], enabled, row["params"])
        self._sync_jobs_from_db()
        return {"ok": True, "id": task_id, "enabled": enabled}

    def remove(self, task_id: str) -> Dict[str, Any]:
        memory.delete_schedule(task_id)
        self._sync_jobs_from_db()
        return {"ok": True}

    def run_now(self, task_id: str) -> Dict[str, Any]:
        return self._run_job(task_id)


automation_center = AutomationCenter()
