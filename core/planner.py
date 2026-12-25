"""Structured Task Planner with Natural Language, Informal English & Follow-Up Support."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from core.memory import memory
from core.tools import TOOL_REGISTRY, tool_catalog_summary


PATRIK_STYLE = (
    "You are PATRIK, a calm, resourceful personal assistant. Lead with the useful answer. "
    "Use natural spoken sentences, occasional dry wit, and one practical suggestion when helpful. "
    "Skip introductions. Ask a short question if the intent is unclear. Never claim an action "
    "succeeded or report live readings without evidence. "
)


def local_briefing():
    import datetime
    import psutil
    from pathlib import Path
    now = datetime.datetime.now()
    parts = [now.strftime("It's %A, %I:%M %p.").replace(", 0", ", ")]
    advice = []
    try:
        battery = psutil.sensors_battery()
        if battery is not None:
            power = "plugged in" if battery.power_plugged else "on battery"
            parts.append(f"Battery at {battery.percent:.0f} percent, {power}.")
            if not battery.power_plugged and battery.percent <= 20:
                advice.append("I'd plug in the charger now.")
    except (OSError, psutil.Error, AttributeError):
        pass
    try:
        ram = psutil.virtual_memory().percent
        parts.append(f"Memory usage is {ram:.0f} percent.")
        if ram >= 90:
            advice.append("Closing unused apps could help.")
    except (OSError, psutil.Error):
        pass
    try:
        disk = psutil.disk_usage(Path.home().anchor)
        parts.append(f"{disk.free / 2**30:.1f} gigabytes free on the home drive.")
        if disk.percent >= 95:
            advice.insert(0, "Storage is low. Consider reviewing large files.")
    except (OSError, psutil.Error):
        pass
    return " ".join(parts + advice[:1])


def _extract_last_recommended_repair() -> Optional[str]:
    tasks = memory.list_tasks(10)
    for t in tasks:
        res = t.get("result") or {}
        for step_r in res.get("results", []):
            out = step_r.get("output") or {}
            findings = out.get("findings") or []
            for f in findings:
                if f.get("recommended_action"):
                    return f["recommended_action"]
    return None


def fast_intent_plan(instruction: str, history: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any] | None:
    """
    Deterministic high-confidence intent router handling natural English,
    informal/short phrasing, spelling errors, language commands, and follow-ups.
    """
    from core.intent_guard import explicit_plan
    explicit = explicit_plan(instruction)
    if explicit is not None:
        return explicit
    txt = instruction.strip()
    low = re.sub(r"\s+", " ", txt.lower()).strip(" .?!,")

    # 1. Emergency Stop
    if any(p in low for p in ("stop all running", "emergency stop", "halt all agents", "stop everything", "stop all tasks", "abort everything")):
        return {
            "agent": "Main Coordinator",
            "objective": "Activate global Emergency Stop",
            "steps": [{"tool": "trigger_emergency_stop", "args": {}, "rationale": "User requested immediate halt."}],
        }

    phrase = re.sub(r"^(?:hey )?patri[c]?k[, ]+", "", low)
    if phrase in ("brief me", "give me a briefing", "morning briefing", "status report", "give me a status report", "system briefing"):
        return {"agent": "Main Coordinator", "objective": "Local briefing",
                "steps": [], "direct_reply": local_briefing()}
    if phrase in ("hello", "hello patrik", "hey patrik", "are you there", "are you online"):
        return {"agent": "Main Coordinator", "objective": "Greeting",
                "steps": [], "direct_reply": "I'm here. What shall we tackle?"}

    # 2. Persistent Language Preference Commands
    if any(p in low for p in (
        "chat in english", "all chats in english", "all chat in english", "speak in english",
        "respond in english", "english only", "change language to english", "switch to english",
    )):
        return {
            "agent": "Memory Agent",
            "objective": "Set persistent response language to English",
            "steps": [{"tool": "set_language_preference", "args": {"language": "en"}, "rationale": "Persist English language preference."}],
        }

    if any(p in low for p in ("chat in malayalam", "speak in malayalam", "change language to malayalam", "switch to malayalam")):
        return {
            "agent": "Memory Agent",
            "objective": "Set persistent response language to Malayalam",
            "steps": [{"tool": "set_language_preference", "args": {"language": "ml"}, "rationale": "Persist Malayalam language preference."}],
        }

    # 3. Follow-Up Commands ("Explain that again", "What did you just do?", "Fix the issue you found")
    if any(p in low for p in ("explain that", "simple english", "explain again", "simplify that", "in simple words")):
        return {
            "agent": "Main Coordinator",
            "objective": "Re-explain the most recent findings in simple English",
            "followup_type": "explain_last",
            "steps": [],
        }

    if any(p in low for p in ("what did you just do", "what did u do", "last action", "what happened")):
        return {
            "agent": "Main Coordinator",
            "objective": "Report the most recent task and its verification outcome",
            "followup_type": "last_action",
            "steps": [],
        }

    if any(p in low for p in ("fix the issue", "fix the problem", "fix it", "repair the issue", "fix what you found")):
        rec_repair = _extract_last_recommended_repair()
        if rec_repair:
            return {
                "agent": "System Doctor",
                "objective": f"Request authorization to run recommended repair '{rec_repair}'",
                "steps": [{"tool": "run_repair_workflow", "args": {"repair_id": rec_repair}, "rationale": "Address previously detected finding."}],
            }
        return {
            "agent": "System Doctor",
            "objective": "Investigate laptop issues before recommending a repair",
            "steps": [{"tool": "investigate_system_health", "args": {}, "rationale": "No specific automated repair queued yet; run diagnostics first."}],
        }

    # 4. General / Broad Health & Slowness Queries (Auto-run composite safe read-only diagnostics)
    if any(p in low for p in (
        "what is wrong", "whats wrong", "what's wrong", "issue in lap", "issue that have in lap",
        "problem with my laptop", "problem in my laptop", "laptop slow", "pc slow", "why is my lap",
        "check everything", "full health check", "full diagnostic", "find the problem",
        "make my laptop faster", "make my pc faster", "speed up my laptop", "optimize my laptop",
        "diagnose my laptop", "how is my laptop",
    )):
        return {
            "agent": "System Doctor",
            "objective": "Perform complete read-only laptop health & root-cause investigation",
            "steps": [{"tool": "investigate_system_health", "args": {}, "rationale": "Inspect CPU, GPU, RAM + processes, disk, battery, network, and Windows logs."}],
        }

    # 5. RAM & Process Usage Queries
    if any(p in low for p in ("using my ram", "using ram", "high ram", "memory usage", "using memory", "using my cpu", "top processes", "running apps", "what apps are running")):
        return {
            "agent": "System Doctor",
            "objective": "Identify processes consuming RAM and CPU",
            "steps": [
                {"tool": "get_system_performance", "args": {}, "rationale": "Measure RAM/CPU and list top memory consumers."},
                {"tool": "list_running_apps", "args": {}, "rationale": "List active user applications."},
            ],
        }

    # 6. Battery Health
    if any(p in low for p in ("battery", "charge cycle", "charging", "ബാറ്ററി")):
        return {
            "agent": "System Doctor",
            "objective": "Check laptop battery health, wear, cycle count, and charge status",
            "steps": [
                {"tool": "get_battery_health", "args": {}, "rationale": "Read design vs full-charge capacity and cycle count."},
                {"tool": "get_system_performance", "args": {}, "rationale": "Get live battery percent and charging status."},
            ],
        }

    # 7. Performance Snapshot
    if any(p in low for p in ("laptop performance", "cpu usage", "ram usage", "system performance", "hardware stats", "check performance", "പെർഫോമൻസ്")):
        return {
            "agent": "System Doctor",
            "objective": "Collect real-time hardware performance readings",
            "steps": [{"tool": "get_system_performance", "args": {}, "rationale": "Measure CPU, GPU, RAM, disk I/O, and battery."}],
        }

    # 8. Wi-Fi & Network Diagnostics
    if any(p in low for p in ("wifi", "wi-fi", "internet", "network", "dns", "net slow", "connection slow", "നെറ്റ്‌വർക്ക്", "വൈഫൈ")):
        if any(w in low for w in ("flush dns", "clear dns", "reset dns")):
            return {
                "agent": "Network Agent",
                "objective": "Flush DNS resolver cache (with UAC approval) and verify connectivity",
                "steps": [{"tool": "flush_dns_cache", "args": {}, "rationale": "Clear stale DNS entries."}],
            }
        return {
            "agent": "Network Agent",
            "objective": "Diagnose Wi-Fi signal, gateway, DNS, and internet speed/latency",
            "steps": [{"tool": "diagnose_network", "args": {}, "rationale": "Test Wi-Fi signal, gateway ping, internet ping, and DNS."}],
        }

    # 9. Windows Error Logs / Diagnostics
    if any(p in low for p in ("windows for errors", "windows errors", "system errors", "diagnose windows", "check for errors", "event log")):
        return {
            "agent": "System Doctor",
            "objective": "Inspect Windows Event Logs, services, drivers, and disk health",
            "steps": [{"tool": "run_windows_diagnostics", "args": {}, "rationale": "Collect Windows Event Log and service diagnostics."}],
        }

    # 10. Security Checks
    if any(p in low for p in ("laptop is safe", "pc is safe", "am i safe", "security status", "defender", "firewall", "check security", "virus")):
        return {
            "agent": "Security Agent",
            "objective": "Audit Windows Defender, Firewall, active connections, and suspicious processes",
            "steps": [{"tool": "security_overview", "args": {}, "rationale": "Inspect security posture without modifying files."}],
        }

    # 11. Application Open / Close / Restart
    m_open = re.match(r"^(?:please\s+)?(?:open|launch|start|run)\s+([a-zA-Z0-9 ._-]{2,40})$", low)
    if m_open and not any(w in low for w in ("website", "http", "url", ".com", ".org")):
        app = m_open.group(1).strip()
        return {
            "agent": "Windows Operator",
            "objective": f"Launch application '{app}'",
            "steps": [{"tool": "launch_app", "args": {"app_name": app}, "rationale": f"Start {app} on Windows."}],
        }

    m_close = re.match(r"^(?:please\s+)?(?:close|quit|exit|kill)\s+([a-zA-Z0-9 ._-]{2,40})$", low)
    if m_close:
        app = m_close.group(1).strip()
        if not app.endswith(".exe") and app in ("notepad", "chrome", "calc", "calculator", "mspaint", "paint", "code", "vscode"):
            app_map = {"notepad": "notepad.exe", "chrome": "chrome.exe", "calc": "CalculatorApp.exe", "calculator": "CalculatorApp.exe", "paint": "mspaint.exe", "vscode": "Code.exe", "code": "Code.exe"}
            app = app_map.get(app, app)
        return {
            "agent": "Windows Operator",
            "objective": f"Gracefully close '{app}' (confirmation required)",
            "steps": [{"tool": "close_app", "args": {"name": app}, "rationale": f"Close {app} gracefully."}],
        }

    # 12. Files, Screen, Clipboard, Volume, Dev
    if "downloaded pdf" in low or ("find" in low and "pdf" in low):
        return {
            "agent": "Productivity Agent",
            "objective": "Search authorized folders for PDF files",
            "steps": [{"tool": "search_files", "args": {"query": "", "ext": "pdf"}, "rationale": "Locate downloaded PDF files."}],
        }

    if any(p in low for p in ("clipboard", "what did i copy")):
        return {
            "agent": "Windows Operator",
            "objective": "Read Windows clipboard contents",
            "steps": [{"tool": "get_clipboard", "args": {}, "rationale": "Read current clipboard text."}],
        }

    m_vol = re.search(r"(?:set\s+)?volume\s+(?:to\s+)?(\d{1,3})", low)
    if m_vol:
        return {
            "agent": "Windows Operator",
            "objective": f"Set speaker volume to {m_vol.group(1)}%",
            "steps": [{"tool": "set_volume", "args": {"level_pct": min(100, int(m_vol.group(1)))}, "rationale": "Update Windows master volume."}],
        }

    if any(p in low for p in ("what is on my screen", "read my screen", "analyze screen", "ocr screen")):
        return {
            "agent": "Windows Operator",
            "objective": "Capture screen and extract visible text",
            "steps": [{"tool": "analyze_screen", "args": {}, "rationale": "Run WinRT OCR / vision analysis."}],
        }

    if any(p in low for p in ("create a python project", "create python project", "new python project")):
        m_name = re.search(r"(?:named|called)\s+([a-zA-Z0-9_-]+)", txt, re.I)
        proj = m_name.group(1) if m_name else "patrik_python_app"
        return {
            "agent": "Developer Agent",
            "objective": f"Scaffold Python project '{proj}'",
            "steps": [{"tool": "create_dev_project", "args": {"project_name": proj, "template": "python"}, "rationale": "Create starter project with tests."}],
        }

    return None


def build_planner_prompt(instruction: str, history: Optional[List[Dict[str, Any]]] = None, language: str = "en") -> List[Dict[str, str]]:
    catalog = json.dumps(tool_catalog_summary(), indent=2)
    lang_rule = "Always respond in clear, simple English." if language == "en" else "Respond in Malayalam as requested by user."
    hist_lines = []
    for m in (history or [])[-6:]:
        hist_lines.append(f"{m['role']}: {m['content'][:220]}")
    hist_ctx = "\n".join(hist_lines)

    sys_msg = (
        "You are PATRIK AI Ultimate's Main Coordinator & Planner on Windows 11. "
        f"{PATRIK_STYLE}{lang_rule} "
        "Return ONLY valid JSON with keys:\n"
        '  "agent": exact name from ["Main Coordinator","Windows Operator","System Doctor","Security Agent","Network Agent","Developer Agent","Productivity Agent","Research Agent","Memory Agent"],\n'
        '  "objective": short string,\n'
        '  "steps": list of {"tool": exact_tool_name, "args": dict, "rationale": string} (or [] if conversational),\n'
        '  "direct_reply": clear answer ONLY when steps is [].\n'
        "Example 1: User 'check disk and memory' -> "
        '{"agent":"System Doctor","objective":"Check RAM and disk usage","steps":[{"tool":"get_system_performance","args":{},"rationale":"Read RAM and disk metrics"}],"direct_reply":""}\n'
        "Example 2: User 'hello patrik' -> "
        '{"agent":"Main Coordinator","objective":"Greet user","steps":[],"direct_reply":"I\'m here. What shall we tackle?"}\n'
        "Rules: Use ONLY exact tool names from TOOL REGISTRY. Never invent tools, repair IDs, or shell commands.\n"
        f"RECENT CONTEXT:\n{hist_ctx}\n\nTOOL REGISTRY:\n{catalog}"
    )
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": instruction}]


def validate_plan(raw_plan: Dict[str, Any]) -> Dict[str, Any]:
    valid_agents = {
        "Main Coordinator", "Windows Operator", "System Doctor", "Security Agent",
        "Network Agent", "Developer Agent", "Productivity Agent", "Research Agent", "Memory Agent",
    }
    agent = raw_plan.get("agent", "Main Coordinator")
    if agent not in valid_agents:
        agent = "Main Coordinator"

    steps_out: List[Dict[str, Any]] = []
    for st in raw_plan.get("steps", []) or []:
        if not isinstance(st, dict):
            continue
        tname = st.get("tool")
        if tname in TOOL_REGISTRY:
            steps_out.append({
                "tool": tname,
                "args": st.get("args") if isinstance(st.get("args"), dict) else {},
                "rationale": str(st.get("rationale", "")),
            })
    return {
        "agent": agent,
        "objective": str(raw_plan.get("objective", "Assist user")),
        "steps": steps_out[:6],
        "direct_reply": str(raw_plan.get("direct_reply", "")),
        "followup_type": raw_plan.get("followup_type", ""),
    }
