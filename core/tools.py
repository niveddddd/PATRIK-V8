"""Structured Tool Registry with Strict Pydantic Parameter Validation & Risk Levels."""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Type

from pydantic import BaseModel, Field, field_validator

from config import load_config, save_config
from core.memory import memory
from core.state import emergency_stop
from modules.browser import browser_automation
from modules.developer import developer_workspace
from modules.file_manager import file_manager
from modules.performance import performance_monitor
from modules.scheduler import automation_center
from modules.screen_control import capture_and_analyze
from modules.security import security_center
from modules.system_doctor import system_doctor
from modules.wifi_sense import wifi_sense
from modules.windows_control import (
    close_application,
    discover_installed_apps,
    execute_power_action,
    get_active_window_info,
    get_clipboard,
    get_system_settings_info,
    launch_application,
    list_running_apps,
    restart_application,
    set_brightness,
    set_clipboard,
    set_volume,
)


class InvestigationArgs(BaseModel):
    topic: str
    repair: bool = False


class EmptyArgs(BaseModel):
    pass


class AppLaunchArgs(BaseModel):
    app_name: str = Field(..., min_length=1, max_length=120)
    args: List[str] = Field(default_factory=list)


class AppCloseArgs(BaseModel):
    name: Optional[str] = None
    pid: Optional[int] = None


class VolumeArgs(BaseModel):
    level_pct: Optional[int] = Field(default=None, ge=0, le=100)
    mute: Optional[bool] = None


class BrightnessArgs(BaseModel):
    level_pct: int = Field(..., ge=5, le=100)


class ClipboardSetArgs(BaseModel):
    text: str = Field(..., min_length=1, max_length=8000)


class PowerArgs(BaseModel):
    action: str = Field(..., pattern="^(lock|sleep|restart|shutdown)$")


class RepairArgs(BaseModel):
    repair_id: str = Field(..., min_length=2, max_length=60)

    @field_validator("repair_id")
    @classmethod
    def validate_repair_id(cls, v: str) -> str:
        if v not in system_doctor.REPAIR_CATALOG:
            valid = ", ".join(sorted(system_doctor.REPAIR_CATALOG.keys()))
            raise ValueError(f"Unknown repair_id '{v}'. Valid repairs: {valid}")
        return v


class LanguageArgs(BaseModel):
    language: str = Field(..., pattern="^(en|ml)$")


class FileSearchArgs(BaseModel):
    query: str = Field(default="", max_length=150)
    ext: str = ""
    directory: Optional[str] = None


class NoteArgs(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    content: str = Field(..., min_length=1, max_length=4000)


class PreferenceArgs(BaseModel):
    key: str = Field(..., min_length=1, max_length=80)
    value: str = Field(..., min_length=1, max_length=1000)


class ReminderArgs(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    message: str = Field(..., min_length=1, max_length=500)
    interval_seconds: int = Field(default=60, ge=15, le=86400)


class DevCreateArgs(BaseModel):
    project_name: str = Field(..., min_length=1, max_length=80)
    template: str = Field(default="python", pattern="^(python|web)$")
    workspace: Optional[str] = None


class BrowserOpenArgs(BaseModel):
    url: str = Field(..., min_length=3, max_length=500)


class WebSearchArgs(BaseModel):
    query: str = Field(..., min_length=1, max_length=300)


class ToolSpec:
    def __init__(
        self,
        name: str,
        agent: str,
        description: str,
        level: int,
        risk: str,
        schema: Type[BaseModel],
        fn: Callable[[BaseModel], Dict[str, Any]],
    ) -> None:
        self.name = name
        self.agent = agent
        self.description = description
        self.level = level
        self.risk = risk
        self.schema = schema
        self.fn = fn


def _set_language(language: str) -> Dict[str, Any]:
    cfg = load_config()
    cfg.ai_language = language
    if language == "en":
        cfg.voice_language = "en"
    save_config(cfg)
    memory.set_preference("language", language, "explicit_user")
    label = "English" if language == "en" else "Malayalam"
    return {"ok": True, "language": language, "label": label, "message": f"Language preference saved: {label} (persisted across restarts)."}


def _build_registry() -> Dict[str, ToolSpec]:
    from modules.specific_diagnostics import update_errors, driver_problems, network_processes
    from modules.autonomous_engineer import investigate
    from modules.engineer_plus import run as engineer_plus
    specs = [
        ToolSpec("engineer_plus", "System Doctor", "Bounded maintenance diagnostics and recommendations", 1, "none", InvestigationArgs, lambda a: engineer_plus(a.topic)),
        ToolSpec("autonomous_investigation", "System Doctor", "Investigate Windows issues using bounded probes", 1, "none", InvestigationArgs, lambda a: investigate(a.topic, a.repair)),
        ToolSpec("windows_update_errors", "System Doctor", "Read recent Windows Update error events", 1, "none", EmptyArgs, lambda _: update_errors()),
        ToolSpec("driver_problems", "System Doctor", "Read device problem codes", 1, "none", EmptyArgs, lambda _: driver_problems()),
        ToolSpec("network_processes", "Network Agent", "List processes with remote socket connections", 1, "none", EmptyArgs, lambda _: network_processes()),
        ToolSpec(
            "investigate_system_health",
            "System Doctor",
            "Run complete read-only laptop health & root-cause investigation (CPU, GPU, RAM + top processes, disk + I/O, battery health, Wi-Fi/DNS, event logs, services, drivers).",
            1,
            "none",
            EmptyArgs,
            lambda _a: system_doctor.run_diagnostics(),
        ),
        ToolSpec(
            "get_system_performance",
            "System Doctor",
            "Get real-time CPU, GPU, RAM, top processes, disk I/O, battery, and uptime readings.",
            1,
            "none",
            EmptyArgs,
            lambda _a: performance_monitor.snapshot(include_battery_health=True, include_top_processes=True),
        ),
        ToolSpec(
            "get_battery_health",
            "System Doctor",
            "Generate and read Windows battery health report (design vs full-charge capacity, wear %, cycles).",
            1,
            "none",
            EmptyArgs,
            lambda _a: performance_monitor.get_battery_health(force_refresh=True),
        ),
        ToolSpec(
            "run_windows_diagnostics",
            "System Doctor",
            "Inspect Windows Event Logs, services, drivers, disk health, and temp bloat.",
            1,
            "none",
            EmptyArgs,
            lambda _a: system_doctor.run_diagnostics(),
        ),
        ToolSpec(
            "run_repair_workflow",
            "System Doctor",
            "Run or request authorization for a valid System Doctor repair: " + ", ".join(sorted(system_doctor.REPAIR_CATALOG.keys())),
            4,
            "medium",
            RepairArgs,
            lambda a: system_doctor.execute_repair(a.repair_id),
        ),
        ToolSpec(
            "diagnose_network",
            "Network Agent",
            "Diagnose Wi-Fi signal, band, channel, gateway ping, internet ping, packet loss, and DNS resolution.",
            1,
            "none",
            EmptyArgs,
            lambda _a: wifi_sense.diagnostics(),
        ),
        ToolSpec(
            "flush_dns_cache",
            "Network Agent",
            "Request UAC elevation to flush Windows DNS resolver cache and verify DNS recovery.",
            4,
            "low",
            EmptyArgs,
            lambda _a: wifi_sense.flush_dns_and_verify(),
        ),
        ToolSpec(
            "security_overview",
            "Security Agent",
            "Check Windows Defender, Firewall, USB devices, active connections, flagged processes, and startup apps.",
            1,
            "none",
            EmptyArgs,
            lambda _a: security_center.overview(),
        ),
        ToolSpec(
            "launch_app",
            "Windows Operator",
            "Open an installed Windows application (e.g. Chrome, Notepad, Calculator, Explorer, VS Code).",
            2,
            "low",
            AppLaunchArgs,
            lambda a: launch_application(a.app_name, a.args),
        ),
        ToolSpec(
            "close_app",
            "Windows Operator",
            "Gracefully close a non-critical running application by name or PID.",
            2,
            "confirm",
            AppCloseArgs,
            lambda a: close_application(pid=a.pid, name=a.name),
        ),
        ToolSpec(
            "restart_app",
            "Windows Operator",
            "Restart a non-critical Windows application.",
            2,
            "confirm",
            AppLaunchArgs,
            lambda a: restart_application(a.app_name),
        ),
        ToolSpec(
            "list_running_apps",
            "Windows Operator",
            "List active running Windows applications and memory/CPU usage.",
            1,
            "none",
            EmptyArgs,
            lambda _a: {"apps": list_running_apps(25)},
        ),
        ToolSpec(
            "list_installed_apps",
            "Windows Operator",
            "Search installed Windows applications.",
            1,
            "none",
            EmptyArgs,
            lambda _a: {"apps": discover_installed_apps("", 40)},
        ),
        ToolSpec(
            "set_volume",
            "Windows Operator",
            "Adjust system speaker volume percentage (0-100) or mute.",
            2,
            "low",
            VolumeArgs,
            lambda a: set_volume(a.level_pct, a.mute),
        ),
        ToolSpec(
            "set_brightness",
            "Windows Operator",
            "Adjust laptop display brightness percentage (5-100).",
            2,
            "low",
            BrightnessArgs,
            lambda a: set_brightness(a.level_pct),
        ),
        ToolSpec(
            "get_clipboard",
            "Windows Operator",
            "Read current Windows clipboard text.",
            1,
            "none",
            EmptyArgs,
            lambda _a: get_clipboard(),
        ),
        ToolSpec(
            "set_clipboard",
            "Windows Operator",
            "Copy text to Windows clipboard.",
            2,
            "low",
            ClipboardSetArgs,
            lambda a: set_clipboard(a.text),
        ),
        ToolSpec(
            "get_windows_settings",
            "Windows Operator",
            "Read Windows audio, display, Bluetooth, startup, and OS version info.",
            1,
            "none",
            EmptyArgs,
            lambda _a: get_system_settings_info(),
        ),
        ToolSpec(
            "power_action",
            "Windows Operator",
            "Lock, sleep, restart, or shut down the laptop (requires explicit confirmation).",
            2,
            "confirm",
            PowerArgs,
            lambda a: execute_power_action(a.action),
        ),
        ToolSpec(
            "analyze_screen",
            "Windows Operator",
            "Capture current screen and extract visible text via OCR / configured vision model.",
            1,
            "none",
            EmptyArgs,
            lambda _a: capture_and_analyze(),
        ),
        ToolSpec(
            "get_active_window",
            "Windows Operator",
            "Inspect currently active foreground window and focused UI control.",
            1,
            "none",
            EmptyArgs,
            lambda _a: get_active_window_info(),
        ),
        ToolSpec(
            "search_files",
            "Productivity Agent",
            "Search authorized user folders (Documents, Downloads, Pictures, PATRIK-AI) for files by name or extension.",
            1,
            "none",
            FileSearchArgs,
            lambda a: file_manager.search(a.query, directory=a.directory, ext=a.ext),
        ),
        ToolSpec(
            "save_note",
            "Memory Agent",
            "Save a personal note in PATRIK local memory.",
            2,
            "low",
            NoteArgs,
            lambda a: {"ok": True, "note_id": memory.add_note(a.title, a.content)},
        ),
        ToolSpec(
            "save_preference",
            "Memory Agent",
            "Remember a user preference or explicit feedback.",
            2,
            "low",
            PreferenceArgs,
            lambda a: (memory.set_preference(a.key, a.value, "explicit_ai"), {"ok": True, "key": a.key, "value": a.value})[1],
        ),
        ToolSpec(
            "set_language_preference",
            "Memory Agent",
            "Persist assistant response language ('en' for English, 'ml' for Malayalam).",
            2,
            "low",
            LanguageArgs,
            lambda a: _set_language(a.language),
        ),
        ToolSpec(
            "create_reminder",
            "Productivity Agent",
            "Schedule a recurring or timed reminder notification.",
            2,
            "low",
            ReminderArgs,
            lambda a: automation_center.create_or_update(
                name=a.name,
                job_type="reminder",
                spec=f"interval:{a.interval_seconds}",
                enabled=True,
                params={"message": a.message},
            ),
        ),
        ToolSpec(
            "create_dev_project",
            "Developer Agent",
            "Create a new Python or Web software project inside an authorized workspace.",
            2,
            "low",
            DevCreateArgs,
            lambda a: developer_workspace.create_project(
                a.workspace or load_config().dev_workspaces[0], a.project_name, a.template
            ),
        ),
        ToolSpec(
            "open_website",
            "Research Agent",
            "Open a website via Playwright and extract its text safely.",
            2,
            "low",
            BrowserOpenArgs,
            lambda a: browser_automation.open_and_extract(a.url),
        ),
        ToolSpec(
            "search_web",
            "Research Agent",
            "Search the web via DuckDuckGo in Playwright and return results.",
            2,
            "low",
            WebSearchArgs,
            lambda a: browser_automation.search_web(a.query),
        ),
        ToolSpec(
            "trigger_emergency_stop",
            "Main Coordinator",
            "Immediately stop all running agent tasks, streaming, listening, and remote input.",
            1,
            "none",
            EmptyArgs,
            lambda _a: emergency_stop.trigger("Triggered via AI command", "ai_tool"),
        ),
    ]
    return {s.name: s for s in specs}


TOOL_REGISTRY: Dict[str, ToolSpec] = _build_registry()


def tool_catalog_summary() -> List[Dict[str, Any]]:
    return [
        {
            "name": t.name,
            "agent": t.agent,
            "description": t.description,
            "level": t.level,
            "risk": t.risk,
            "parameters": list(t.schema.model_fields.keys()),
        }
        for t in TOOL_REGISTRY.values()
    ]
