"""Wi-Fi Sense & Network Intelligence: Real adapter telemetry, ping/DNS tests, and safe repairs."""
from __future__ import annotations

import json
import re
import socket
import subprocess
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any, Deque, Dict, List

from core.logger import log_audit
from core.permissions import permission_manager
from modules.admin_helper import run_elevated_operation
from modules.performance import performance_monitor


class WifiSense:
    def __init__(self) -> None:
        self.history: Deque[Dict[str, Any]] = deque(maxlen=120)

    @staticmethod
    def _parse_wlan_interfaces() -> Dict[str, Any]:
        try:
            proc = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True, text=True, timeout=6)
            raw = proc.stdout or ""
            if "There is no wireless interface" in raw or proc.returncode != 0:
                return {"connected": False, "raw": raw.strip()}

            fields: Dict[str, str] = {}
            for line in raw.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    fields[k.strip().lower()] = v.strip()

            state = fields.get("state", "").lower()
            signal_str = fields.get("signal", "0%").replace("%", "").strip()
            return {
                "connected": state == "connected",
                "state": fields.get("state", "unknown"),
                "adapter": fields.get("name", ""),
                "description": fields.get("description", ""),
                "ssid": fields.get("ssid", ""),
                "bssid": fields.get("bssid", ""),
                "radio_type": fields.get("radio type", ""),
                "band": fields.get("band", fields.get("radio type", "")),
                "channel": fields.get("channel", ""),
                "signal_pct": int(signal_str) if signal_str.isdigit() else None,
                "rx_rate_mbps": fields.get("receive rate (mbps)", ""),
                "tx_rate_mbps": fields.get("transmit rate (mbps)", ""),
            }
        except Exception as exc:
            return {"connected": False, "error": str(exc)}

    @staticmethod
    def _get_ip_gateway_dns() -> Dict[str, Any]:
        try:
            ps = (
                "Get-NetIPConfiguration | Where-Object {$_.IPv4DefaultGateway -ne $null -or $_.NetAdapter.Status -eq 'Up'} "
                "| Select-Object InterfaceAlias, @{N='IPv4';E={$_.IPv4Address.IPAddress}}, "
                "@{N='Gateway';E={$_.IPv4DefaultGateway.NextHop}}, "
                "@{N='DNS';E={$_.DNSServer.ServerAddresses}} | ConvertTo-Json -Depth 3 -Compress"
            )
            proc = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=8)
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout)
                items = data if isinstance(data, list) else [data]
                primary = next((i for i in items if i.get("Gateway")), items[0] if items else {})
                return {"interfaces": items, "primary": primary}
        except Exception as exc:
            return {"interfaces": [], "primary": {}, "error": str(exc)}
        return {"interfaces": [], "primary": {}}

    @staticmethod
    def _ping(host: str, count: int = 3) -> Dict[str, Any]:
        try:
            proc = subprocess.run(
                ["ping", "-n", str(count), "-w", "1500", host],
                capture_output=True,
                text=True,
                timeout=10,
            )
            out = proc.stdout or ""
            loss_m = re.search(r"\((\d+)%\s*loss\)", out, re.I)
            avg_m = re.search(r"Average\s*=\s*(\d+)ms", out, re.I)
            loss_pct = int(loss_m.group(1)) if loss_m else (0 if proc.returncode == 0 else 100)
            avg_ms = int(avg_m.group(1)) if avg_m else None
            return {
                "host": host,
                "reachable": proc.returncode == 0 and loss_pct < 100,
                "packet_loss_pct": loss_pct,
                "latency_ms": avg_ms,
            }
        except Exception as exc:
            return {"host": host, "reachable": False, "packet_loss_pct": 100, "latency_ms": None, "error": exc if isinstance(exc, str) else str(exc)}

    @staticmethod
    def _dns_test(domain: str = "example.com") -> Dict[str, Any]:
        t0 = time.perf_counter()
        try:
            infos = socket.getaddrinfo(domain, 443, type=socket.SOCK_STREAM)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            ips = sorted({i[4][0] for i in infos})
            return {"ok": True, "domain": domain, "resolved_ips": ips[:4], "latency_ms": elapsed_ms}
        except Exception as exc:
            return {"ok": False, "domain": domain, "error": str(exc), "latency_ms": None}

    def diagnostics(self) -> Dict[str, Any]:
        wlan = self._parse_wlan_interfaces()
        ip_cfg = self._get_ip_gateway_dns()
        primary = ip_cfg.get("primary") or {}
        gateway_ip = primary.get("Gateway")
        if isinstance(gateway_ip, list):
            gateway_ip = gateway_ip[0] if gateway_ip else None

        gw_ping = self._ping(gateway_ip, count=2) if gateway_ip else {"reachable": False, "note": "No default gateway"}
        inet_ping = self._ping("1.1.1.1", count=2)
        dns_res = self._dns_test("example.com")
        perf_net = performance_monitor.snapshot(include_battery_health=False)["network_io"]

        status = "healthy"
        issues: List[str] = []
        if not wlan.get("connected") and not gateway_ip:
            status = "disconnected"
            issues.append("No active Wi-Fi or wired network gateway detected.")
        else:
            if not gw_ping.get("reachable"):
                status = "degraded"
                issues.append("Default gateway unreachable.")
            if not inet_ping.get("reachable"):
                status = "degraded"
                issues.append("Internet ping to 1.1.1.1 failed.")
            if not dns_res.get("ok"):
                status = "degraded"
                issues.append("DNS name resolution failed.")
            if wlan.get("signal_pct") is not None and wlan["signal_pct"] < 45:
                status = "degraded" if status == "healthy" else status
                issues.append(f"Weak Wi-Fi signal ({wlan['signal_pct']}%). Move closer to router or switch to 5 GHz/Ethernet.")
            if inet_ping.get("latency_ms") and inet_ping["latency_ms"] > 120:
                issues.append(f"High internet latency ({inet_ping['latency_ms']} ms).")
            if inet_ping.get("packet_loss_pct", 0) > 0:
                issues.append(f"Packet loss detected ({inet_ping['packet_loss_pct']}%).")

        sample = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "rx_kbps": perf_net["rx_kbps"],
            "tx_kbps": perf_net["tx_kbps"],
            "internet_latency_ms": inet_ping.get("latency_ms"),
            "gateway_latency_ms": gw_ping.get("latency_ms"),
            "signal_pct": wlan.get("signal_pct"),
        }
        self.history.append(sample)

        return {
            "timestamp": sample["ts"],
            "status": status,
            "issues": issues,
            "wifi": wlan,
            "local_ip": primary.get("IPv4"),
            "gateway": gateway_ip,
            "dns_servers": primary.get("DNS", []),
            "gateway_test": gw_ping,
            "internet_test": inet_ping,
            "internet_ok": bool(inet_ping.get("reachable")),
            "dns_test": dns_res,
            "dns_ok": bool(dns_res.get("ok")),
            "traffic": perf_net,
            "history": list(self.history)[-60:],
        }

    def _run_elevated_flush_and_verify(self) -> Dict[str, Any]:
        before = self.diagnostics()
        exec_res = run_elevated_operation("flush_dns", timeout=45)
        after = self.diagnostics()
        ok = bool(exec_res.get("ok")) and bool(after.get("dns_ok"))
        log_audit("wifi_sense", "flush_dns", "ok" if ok else "failed", {"exec": exec_res})
        return {
            "ok": ok,
            "command_output": (exec_res.get("stdout") or exec_res.get("error") or exec_res.get("stderr") or "").strip(),
            "before": {"dns_ok": before.get("dns_ok"), "dns_latency_ms": before["dns_test"].get("latency_ms")},
            "after": {"dns_ok": after.get("dns_ok"), "dns_latency_ms": after["dns_test"].get("latency_ms")},
            "verification": after,
            "error": "" if ok else (exec_res.get("error") or "DNS flush failed or DNS check remained unhealthy."),
        }

    def flush_dns_and_verify(self) -> Dict[str, Any]:
        """Flushing Windows DNS resolver requires elevation; gate via PermissionManager."""
        if permission_manager.requires_approval("flush_dns", level=4, risk="low"):
            req = permission_manager.request_approval(
                action_name="flush_dns",
                level=4,
                risk="low",
                summary="Flush Windows DNS resolver cache via elevated UAC helper and verify DNS recovery.",
                params={"operation": "flush_dns"},
                executor_fn=self._run_elevated_flush_and_verify,
            )
            return {
                "ok": True,
                "requires_approval": True,
                "approval_request": req,
                "message": "DNS flush requires Administrator authorization (UAC). Approve in Administrator Permissions.",
            }
        return self._run_elevated_flush_and_verify()


wifi_sense = WifiSense()
