"""Real Hardware & Performance Monitoring for PATRIK AI Ultimate."""
from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import psutil

from config import DATA_DIR


class PerformanceMonitor:
    """Collects authentic CPU, GPU, RAM, Disk I/O, Battery Health/Wear, and Network metrics."""

    def __init__(self) -> None:
        self._last_net = psutil.net_io_counters()
        self._last_net_ts = time.monotonic()
        self._last_disk = psutil.disk_io_counters()
        self._last_disk_ts = time.monotonic()
        self._cached_battery_health: Optional[Dict[str, Any]] = None
        self._cached_battery_ts: float = 0.0
        psutil.cpu_percent(interval=None)

    @staticmethod
    def _query_nvidia_gpu() -> Dict[str, Any]:
        try:
            proc = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=name,utilization.gpu,temperature.gpu,memory.used,memory.total,fan.speed",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                return {"available": False, "note": "No NVIDIA GPU reading returned"}
            parts = [p.strip() for p in proc.stdout.strip().splitlines()[0].split(",")]
            if len(parts) < 5:
                return {"available": False, "note": "Unexpected nvidia-smi output"}

            def _num(v: str) -> Optional[float]:
                try:
                    return float(v)
                except Exception:
                    return None

            return {
                "available": True,
                "name": parts[0],
                "usage_pct": _num(parts[1]),
                "temp_c": _num(parts[2]),
                "memory_used_mb": _num(parts[3]),
                "memory_total_mb": _num(parts[4]),
                "fan_pct": _num(parts[5]) if len(parts) > 5 else None,
            }
        except FileNotFoundError:
            return {"available": False, "note": "nvidia-smi not installed"}
        except Exception as exc:
            return {"available": False, "note": str(exc)}

    @staticmethod
    def _query_cpu_temp_wmi() -> Dict[str, Any]:
        try:
            import wmi  # type: ignore
            c = wmi.WMI(namespace="root\\wmi")
            temps = c.MSAcpi_ThermalZoneTemperature()
            if temps:
                celsius = round((float(temps[0].CurrentTemperature) / 10.0) - 273.15, 1)
                if 0.0 < celsius < 130.0:
                    return {"available": True, "temp_c": celsius, "source": "ACPI ThermalZone"}
        except Exception:
            pass
        return {"available": False, "temp_c": None, "note": "Unavailable (sensor requires elevated WMI or hardware driver)"}

    def get_battery_health(self, force_refresh: bool = False) -> Dict[str, Any]:
        now = time.monotonic()
        if self._cached_battery_health and not force_refresh and (now - self._cached_battery_ts) < 600:
            return self._cached_battery_health

        report_path = DATA_DIR / "battery-report.html"
        result: Dict[str, Any] = {"available": False}
        try:
            proc = subprocess.run(
                ["powercfg", "/batteryreport", "/output", str(report_path)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if proc.returncode == 0 and report_path.exists():
                html = report_path.read_text(encoding="utf-8", errors="ignore")
                design_m = re.search(r"DESIGN CAPACITY.*?<td>\s*([\d,]+)\s*mWh", html, re.S | re.I)
                full_m = re.search(r"FULL CHARGE CAPACITY.*?<td>\s*([\d,]+)\s*mWh", html, re.S | re.I)
                cycles_m = re.search(r"CYCLE COUNT.*?<td>\s*([\d,]+|-)", html, re.S | re.I)
                if design_m and full_m:
                    design = int(design_m.group(1).replace(",", ""))
                    full = int(full_m.group(1).replace(",", ""))
                    health_pct = round((full / design) * 100.0, 1) if design > 0 else None
                    wear_pct = round(max(0.0, 100.0 - health_pct), 1) if health_pct is not None else None
                    condition = "Good" if (health_pct or 0) >= 80 else ("Fair" if (health_pct or 0) >= 60 else "Degraded")
                    result = {
                        "available": True,
                        "design_capacity_mwh": design,
                        "full_charge_capacity_mwh": full,
                        "health_pct": health_pct,
                        "wear_pct": wear_pct,
                        "condition": condition,
                        "cycle_count": cycles_m.group(1).strip() if cycles_m else "Unavailable",
                        "report_path": str(report_path),
                    }
        except Exception as exc:
            result = {"available": False, "error": str(exc)}

        self._cached_battery_health = result
        self._cached_battery_ts = now
        return result

    def snapshot(self, include_battery_health: bool = True, include_top_processes: bool = False) -> Dict[str, Any]:
        cpu_pct = psutil.cpu_percent(interval=0.1)
        per_core = psutil.cpu_percent(interval=None, percpu=True)
        freq = psutil.cpu_freq()
        vm = psutil.virtual_memory()
        try:
            swap_pct = psutil.swap_memory().percent
        except (OSError, RuntimeError, psutil.Error):
            swap_pct = None

        disks: List[Dict[str, Any]] = []
        sys_drive = os.environ.get("SystemDrive", "C:") + "\\"
        for part in psutil.disk_partitions(all=False):
            if "cdrom" in part.opts.lower() or not part.fstype:
                continue
            try:
                du = shutil.disk_usage(part.mountpoint)
                used_pct = round((du.used / du.total) * 100.0, 1) if du.total else 0.0
                disks.append({
                    "mount": part.mountpoint,
                    "fstype": part.fstype,
                    "total_gb": round(du.total / (1024 ** 3), 2),
                    "used_gb": round(du.used / (1024 ** 3), 2),
                    "free_gb": round(du.free / (1024 ** 3), 2),
                    "used_pct": used_pct,
                    "free_pct": round(100.0 - used_pct, 1),
                })
            except Exception:
                continue

        primary_disk = next((d for d in disks if d["mount"].upper().startswith(sys_drive[:2].upper())), disks[0] if disks else None)

        # Live Disk I/O activity
        disk_now = psutil.disk_io_counters()
        now_ts = time.monotonic()
        disk_dt = max(0.1, now_ts - self._last_disk_ts)
        disk_read_mb_s = 0.0
        disk_write_mb_s = 0.0
        if disk_now and self._last_disk:
            disk_read_mb_s = round(max(0.0, (disk_now.read_bytes - self._last_disk.read_bytes) / disk_dt / (1024 ** 2)), 2)
            disk_write_mb_s = round(max(0.0, (disk_now.write_bytes - self._last_disk.write_bytes) / disk_dt / (1024 ** 2)), 2)
        self._last_disk = disk_now
        self._last_disk_ts = now_ts

        try:
            bat = psutil.sensors_battery()
        except (AttributeError, OSError, NotImplementedError):
            bat = None
        battery_info: Dict[str, Any] = {
            "present": bat is not None,
            "percent": round(bat.percent, 1) if bat else None,
            "plugged_in": bool(bat.power_plugged) if bat else None,
            "secs_left": bat.secsleft if (bat and bat.secsleft not in (-1, -2)) else None,
        }
        if bat is not None:
            if include_battery_health:
                battery_info["health"] = self.get_battery_health()
            elif self._cached_battery_health:
                battery_info["health"] = self._cached_battery_health

        net_now = psutil.net_io_counters()
        net_dt = max(0.1, now_ts - self._last_net_ts)
        rx_kbps = tx_kbps = 0.0
        if net_now is not None and self._last_net is not None:
            rx_kbps = round(((net_now.bytes_recv - self._last_net.bytes_recv) * 8.0) / net_dt / 1000.0, 2)
            tx_kbps = round(((net_now.bytes_sent - self._last_net.bytes_sent) * 8.0) / net_dt / 1000.0, 2)
        self._last_net = net_now
        self._last_net_ts = now_ts

        gpu = self._query_nvidia_gpu()
        cpu_temp = self._query_cpu_temp_wmi()
        uptime_sec = int(time.time() - psutil.boot_time())

        payload: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "cpu": {
                "usage_pct": cpu_pct,
                "per_core_pct": per_core,
                "cores_physical": psutil.cpu_count(logical=False),
                "cores_logical": psutil.cpu_count(logical=True),
                "freq_mhz": round(freq.current, 0) if freq else None,
                "freq_max_mhz": round(freq.max, 0) if freq else None,
                "temp_c": cpu_temp.get("temp_c"),
                "temp_note": cpu_temp.get("note", cpu_temp.get("source", "")),
            },
            "gpu": gpu,
            "memory": {
                "ram_pct": vm.percent,
                "ram_used_gb": round(vm.used / (1024 ** 3), 2),
                "ram_total_gb": round(vm.total / (1024 ** 3), 2),
                "ram_available_gb": round(vm.available / (1024 ** 3), 2),
                "swap_pct": swap_pct,
            },
            "disks": disks,
            "primary_disk": primary_disk,
            "disk_io": {
                "read_mb_s": disk_read_mb_s,
                "write_mb_s": disk_write_mb_s,
            },
            "battery": battery_info,
            "network_io": {
                "rx_kbps": max(0.0, rx_kbps),
                "tx_kbps": max(0.0, tx_kbps),
                "bytes_recv_mb": round(net_now.bytes_recv / (1024 ** 2), 1) if net_now else None,
                "bytes_sent_mb": round(net_now.bytes_sent / (1024 ** 2), 1) if net_now else None,
            },
            "uptime_sec": uptime_sec,
            "system": {
                "hostname": platform.node(),
                "os": f"{platform.system()} {platform.release()}",
                "os_version": platform.version(),
                "machine": platform.machine(),
                "processor": platform.processor(),
            },
        }
        if include_top_processes or vm.percent >= 70.0:
            payload["top_ram_processes"] = self.top_processes(8)
        return payload

    @staticmethod
    def top_processes(limit: int = 15) -> List[Dict[str, Any]]:
        procs: List[Dict[str, Any]] = []
        for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info", "status"]):
            try:
                info = p.info
                mem_mb = round((info["memory_info"].rss if info["memory_info"] else 0) / (1024 ** 2), 1)
                procs.append({
                    "pid": info["pid"],
                    "name": info["name"] or "unknown",
                    "cpu_pct": round(info["cpu_percent"] or 0.0, 1),
                    "ram_mb": mem_mb,
                    "status": info["status"],
                })
            except Exception:
                continue
        procs.sort(key=lambda x: (x["ram_mb"], x["cpu_pct"]), reverse=True)
        return procs[:limit]


performance_monitor = PerformanceMonitor()
