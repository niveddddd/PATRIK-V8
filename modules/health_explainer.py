"""Read-only health brief with optional loopback-only Ollama commentary."""
from __future__ import annotations

import ipaddress
import json
import math
from urllib.parse import urlsplit


def _numeric(value, maximum=100.0):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= maximum:
        return None
    return round(value, 1)


def _loopback(url):
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
            return False
        return parsed.path in ("", "/") and not parsed.query and not parsed.fragment and (parsed.hostname == "localhost" or ipaddress.ip_address(parsed.hostname or "").is_loopback)
    except ValueError:
        return False


def build_health_brief(snapshot, cfg, engine):
    battery = snapshot.get("battery") or {}
    readings = {
        "CPU use (%)": _numeric((snapshot.get("cpu") or {}).get("usage_pct")),
        "Memory use (%)": _numeric((snapshot.get("memory") or {}).get("ram_pct")),
        "System drive free (GB)": _numeric((snapshot.get("primary_disk") or {}).get("free_gb"), 1_000_000),
        "Battery charge (%)": _numeric(battery.get("percent")),
    }
    findings = []
    if readings["Memory use (%)"] is not None and readings["Memory use (%)"] >= cfg.ram_alert_threshold:
        findings.append("Memory use is high in this sample. In Task Manager, sort the Processes tab by Memory to check what is using it.")
    if readings["CPU use (%)"] is not None and readings["CPU use (%)"] >= cfg.cpu_alert_threshold:
        findings.append("CPU use is high in this sample. Check whether it stays high for a few minutes before taking action.")
    if readings["System drive free (GB)"] is not None and readings["System drive free (GB)"] <= cfg.disk_low_gb_threshold:
        findings.append("Free space is below your configured threshold. Review Storage settings before removing anything.")
    if battery.get("plugged_in") is False and readings["Battery charge (%)"] is not None and readings["Battery charge (%)"] <= cfg.battery_low_threshold:
        findings.append("Battery charge is low and the laptop is not plugged in.")
    if not findings:
        findings.append("No configured warning threshold was crossed in the readings available. One snapshot cannot rule out an ongoing problem.")
    result = {"ok": True, "readings": readings, "findings": findings, "provider": "built_in", "commentary": None}
    if not _loopback(cfg.ollama_url):
        return result
    # No app names, system identifiers, files, history, or user prompt go to the model.
    try:
        explanation = engine.chat([
            {"role": "system", "content": "Explain a one-time laptop telemetry sample in at most two short sentences. Do not diagnose hardware faults, invent causes, repeat unavailable values, or suggest automatic actions. Only use the provided facts."},
            {"role": "user", "content": json.dumps({"readings": readings, "threshold_findings": findings})},
        ], timeout=(1.0, 12.0), num_predict=120, allow_redirects=False, retry_fallback=False, base_url=cfg.ollama_url)
        content = explanation.get("content")
        if explanation.get("ok") and type(content) is str and content.strip():
            result.update(provider="ollama", commentary=content.strip()[:700])
    except Exception:
        pass  # The measured readings and deterministic explanation remain available.
    return result
