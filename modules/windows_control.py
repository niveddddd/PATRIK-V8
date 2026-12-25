"""Windows Control Engine: Applications, Accessibility/Windows, Settings, and Power."""
from __future__ import annotations

import ctypes
import os
import platform
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import psutil

from core.logger import log_audit
from core.state import emergency_stop

CRITICAL_PROCESSES = {
    "system",
    "system idle process",
    "registry",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "services.exe",
    "lsass.exe",
    "winlogon.exe",
    "dwm.exe",
    "svchost.exe",
    "fontdrvhost.exe",
    "memory compression",
    "msmpeng.exe",
}

BUILTIN_APPS = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "explorer": "explorer.exe",
    "paint": "mspaint.exe",
    "cmd": "cmd.exe",
    "terminal": "wt.exe",
    "powershell": "powershell.exe",
    "task manager": "taskmgr.exe",
    "settings": "ms-settings:",
    "chrome": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "edge": r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "vscode": str(Path.home() / "AppData" / "Local" / "Programs" / "Microsoft VS Code" / "Code.exe"),
}


def discover_installed_apps(query: str = "", limit: int = 80) -> List[Dict[str, str]]:
    """Discovers installed applications from Start Menu shortcuts and built-in aliases."""
    apps: Dict[str, Dict[str, str]] = {}
    for name, target in BUILTIN_APPS.items():
        if target.endswith(":") or "." not in target or Path(target).exists() or "\\" not in target:
            apps[name.lower()] = {"name": name.title(), "target": target, "source": "builtin"}

    start_dirs = [
        Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        Path.home() / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    ]
    for root in start_dirs:
        if not root.exists():
            continue
        for lnk in root.rglob("*.lnk"):
            stem = lnk.stem
            key = stem.lower()
            if "uninstall" in key or "help" in key or "readme" in key:
                continue
            if key not in apps:
                apps[key] = {"name": stem, "target": str(lnk), "source": "start_menu"}

    q = query.strip().lower()
    items = [v for k, v in apps.items() if not q or q in k or q in v["name"].lower()]
    items.sort(key=lambda x: x["name"].lower())
    return items[:limit]


def launch_application(app_name: str, args: Optional[List[str]] = None) -> Dict[str, Any]:
    if emergency_stop.is_active():
        return {"ok": False, "error": "Emergency Stop active."}

    q = app_name.strip().lower()
    safe_args = [str(a) for a in (args or []) if len(str(a)) < 500]
    target = BUILTIN_APPS.get(q)

    if not target:
        matches = discover_installed_apps(q, limit=10)
        exact = next((m for m in matches if m["name"].lower() == q), None)
        chosen = exact or (matches[0] if matches else None)
        if chosen:
            target = chosen["target"]

    if not target:
        return {"ok": False, "error": f"Application '{app_name}' not found among installed apps."}

    try:
        if target.endswith(":"):
            os.startfile(target)
            log_audit("windows_control", f"launch:{app_name}", "ok", {"target": target})
            return {"ok": True, "app": app_name, "target": target}
        if target.lower().endswith(".lnk"):
            os.startfile(target)
            log_audit("windows_control", f"launch:{app_name}", "ok", {"target": target})
            return {"ok": True, "app": app_name, "target": target}
        proc = subprocess.Popen([target, *safe_args], close_fds=True)
        log_audit("windows_control", f"launch:{app_name}", "ok", {"pid": proc.pid, "target": target})
        return {"ok": True, "app": app_name, "target": target, "pid": proc.pid}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def list_running_apps(limit: int = 40) -> List[Dict[str, Any]]:
    import win32gui
    import win32process

    windowed_pids: Dict[int, str] = {}
    unresponsive_pids: set[int] = set()

    def _enum_cb(hwnd: int, _extra: Any) -> None:
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        if not title:
            return
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        windowed_pids[pid] = title
        try:
            # 0 = SMTO_ABORTIFHUNG, timeout 150ms
            win32gui.SendMessageTimeout(hwnd, 0, 0, 0, 0x0002, 150)
        except Exception:
            unresponsive_pids.add(pid)

    try:
        win32gui.EnumWindows(_enum_cb, None)
    except Exception:
        pass

    results: List[Dict[str, Any]] = []
    for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info"]):
        try:
            info = p.info
            pid = info["pid"]
            name = info["name"] or ""
            mem_mb = round((info["memory_info"].rss if info["memory_info"] else 0) / (1024 ** 2), 1)
            results.append({
                "pid": pid,
                "name": name,
                "window_title": windowed_pids.get(pid, ""),
                "ram_mb": mem_mb,
                "cpu_pct": round(info["cpu_percent"] or 0.0, 1),
                "unresponsive": pid in unresponsive_pids,
                "critical": name.lower() in CRITICAL_PROCESSES,
            })
        except Exception:
            continue

    results.sort(key=lambda x: (bool(x["window_title"]), x["ram_mb"]), reverse=True)
    return results[:limit]


def close_application(pid: Optional[int] = None, name: Optional[str] = None) -> Dict[str, Any]:
    if emergency_stop.is_active():
        return {"ok": False, "error": "Emergency Stop active."}
    if pid is None and not name:
        return {"ok": False, "error": "Provide pid or name."}

    targets: List[psutil.Process] = []
    for p in psutil.process_iter(["pid", "name"]):
        try:
            pname = (p.info["name"] or "").lower()
            if pid is not None and p.info["pid"] == pid:
                targets.append(p)
            elif name and pname == name.lower():
                targets.append(p)
        except Exception:
            continue

    if not targets:
        return {"ok": False, "error": "No matching running process found."}

    closed = []
    for p in targets:
        pname = (p.name() or "").lower()
        if pname in CRITICAL_PROCESSES or pname == "explorer.exe":
            return {"ok": False, "error": f"Refusing to terminate critical Windows process '{p.name()}'."}
        try:
            import win32con
            import win32gui
            import win32process

            def _close_win(hwnd: int, target_pid: int) -> None:
                _, wpid = win32process.GetWindowThreadProcessId(hwnd)
                if wpid == target_pid and win32gui.IsWindowVisible(hwnd):
                    win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)

            win32gui.EnumWindows(_close_win, p.pid)
            time.sleep(0.4)
            if p.is_running():
                p.terminate()
            closed.append({"pid": p.pid, "name": p.name()})
        except Exception as exc:
            return {"ok": False, "error": f"Failed closing {p.name()}: {exc}"}

    log_audit("windows_control", "close_app", "ok", {"closed": closed})
    return {"ok": True, "closed": closed}


def restart_application(name: str) -> Dict[str, Any]:
    close_res = close_application(name=name)
    time.sleep(0.6)
    launch_res = launch_application(name)
    return {"ok": launch_res.get("ok", False), "close": close_res, "launch": launch_res}


# --- Windows & Accessibility ---
def get_active_window_info() -> Dict[str, Any]:
    try:
        import pygetwindow as gw
        win = gw.getActiveWindow()
        if not win:
            return {"title": "", "available": False}
        info: Dict[str, Any] = {
            "available": True,
            "title": win.title,
            "left": win.left,
            "top": win.top,
            "width": win.width,
            "height": win.height,
            "minimized": win.isMinimized,
            "maximized": win.isMaximized,
        }
        try:
            import uiautomation as auto  # type: ignore
            ctrl = auto.GetFocusedControl()
            if ctrl:
                info["focused_control"] = {
                    "name": ctrl.Name,
                    "control_type": ctrl.ControlTypeName,
                    "class_name": ctrl.ClassName,
                }
        except Exception:
            pass
        return info
    except Exception as exc:
        return {"available": False, "error": str(exc)}


def list_windows() -> List[Dict[str, Any]]:
    try:
        import pygetwindow as gw
        out = []
        for w in gw.getAllWindows():
            if w.title and w.visible:
                out.append({
                    "title": w.title,
                    "left": w.left,
                    "top": w.top,
                    "width": w.width,
                    "height": w.height,
                    "minimized": w.isMinimized,
                    "maximized": w.isMaximized,
                })
        return out[:50]
    except Exception:
        return []


def control_window(title_query: str, action: str, width: Optional[int] = None, height: Optional[int] = None) -> Dict[str, Any]:
    if emergency_stop.is_active():
        return {"ok": False, "error": "Emergency Stop active."}
    try:
        import pygetwindow as gw
        matches = [w for w in gw.getWindowsWithTitle(title_query) if w.title]
        if not matches:
            return {"ok": False, "error": f"No window matching '{title_query}'."}
        w = matches[0]
        if action == "focus":
            if w.isMinimized:
                w.restore()
            w.activate()
        elif action == "minimize":
            w.minimize()
        elif action == "maximize":
            w.maximize()
        elif action == "restore":
            w.restore()
        elif action == "resize" and width and height:
            w.resizeTo(int(width), int(height))
        else:
            return {"ok": False, "error": f"Unsupported window action '{action}'."}
        return {"ok": True, "title": w.title, "action": action}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


# --- Mouse & Keyboard (with Emergency Stop guard) ---
def input_action(kind: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    if emergency_stop.is_active():
        return {"ok": False, "error": "Emergency Stop is active. Input control disabled."}
    from modules.screen_control import _is_secure_or_locked_desktop
    if _is_secure_or_locked_desktop():
        return {"ok": False, "error": "Protected desktop"}
    import pyautogui
    pyautogui.FAILSAFE = True
    try:
        if kind == "move":
            pyautogui.moveTo(int(payload["x"]), int(payload["y"]), duration=0.15)
        elif kind == "click":
            btn = payload.get("button", "left")
            if "x" in payload and "y" in payload:
                pyautogui.click(int(payload["x"]), int(payload["y"]), button=btn)
            else:
                pyautogui.click(button=btn)
        elif kind == "scroll":
            pyautogui.scroll(int(payload.get("clicks", 0)))
        elif kind == "type":
            pyautogui.write(str(payload.get("text", ""))[:500], interval=0.015)
        elif kind == "hotkey":
            keys = [str(k) for k in payload.get("keys", [])][:5]
            if not keys:
                return {"ok": False, "error": "No keys provided."}
            pyautogui.hotkey(*keys)
        else:
            return {"ok": False, "error": f"Unknown input action '{kind}'."}
        log_audit("windows_control", f"input:{kind}", "ok", {})
        return {"ok": True, "kind": kind}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


# --- Volume, Brightness, Clipboard, Devices, System Info ---
def get_volume() -> Dict[str, Any]:
    try:
        import comtypes
        from pycaw.pycaw import AudioUtilities

        comtypes.CoInitialize()
        speakers = AudioUtilities.GetSpeakers()
        volume = speakers.EndpointVolume
        pct = round(volume.GetMasterVolumeLevelScalar() * 100)
        muted = bool(volume.GetMute())
        return {"available": True, "volume_pct": pct, "muted": muted}
    except Exception as exc:
        return {"available": False, "error": str(exc)}


def set_volume(level_pct: Optional[int] = None, mute: Optional[bool] = None) -> Dict[str, Any]:
    if emergency_stop.is_active():
        return {"ok": False, "error": "Emergency Stop active."}
    try:
        import comtypes
        from pycaw.pycaw import AudioUtilities

        comtypes.CoInitialize()
        speakers = AudioUtilities.GetSpeakers()
        volume = speakers.EndpointVolume
        if level_pct is not None:
            clamped = max(0, min(100, int(level_pct)))
            volume.SetMasterVolumeLevelScalar(clamped / 100.0, None)
        if mute is not None:
            volume.SetMute(1 if mute else 0, None)
        return {"ok": True, **get_volume()}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def get_clipboard() -> Dict[str, Any]:
    try:
        import pyperclip
        text = pyperclip.paste()
        return {"ok": True, "text": text, "chars": len(text)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def set_clipboard(text: str) -> Dict[str, Any]:
    if emergency_stop.is_active():
        return {"ok": False, "error": "Emergency Stop active."}
    try:
        import pyperclip
        pyperclip.copy(str(text))
        log_audit("windows_control", "set_clipboard", "ok", {"chars": len(text)})
        return {"ok": True, "chars": len(text)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def get_brightness() -> Dict[str, Any]:
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        val = proc.stdout.strip()
        if proc.returncode == 0 and val.isdigit():
            return {"available": True, "brightness_pct": int(val)}
        return {"available": False, "note": "Display brightness WMI not exposed"}
    except Exception as exc:
        return {"available": False, "error": str(exc)}


def set_brightness(level_pct: int) -> Dict[str, Any]:
    clamped = max(5, min(100, int(level_pct)))
    try:
        cmd = f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1,{clamped})"
        proc = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=6)
        if proc.returncode == 0:
            return {"ok": True, "brightness_pct": clamped}
        return {"ok": False, "error": (proc.stderr or proc.stdout).strip() or "Brightness change unsupported"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def get_system_settings_info() -> Dict[str, Any]:
    """Audio, Display, Bluetooth, Power, Startup, and Windows Version details."""
    def _ps_json(script: str) -> Any:
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", f"{script} | ConvertTo-Json -Depth 3 -Compress"],
                capture_output=True,
                text=True,
                timeout=8,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                import json
                data = json.loads(proc.stdout)
                return data if isinstance(data, list) else [data]
        except Exception:
            pass
        return []

    audio_devs = _ps_json("Get-CimInstance Win32_SoundDevice | Select-Object Name, Status, Manufacturer")
    displays = _ps_json("Get-CimInstance Win32_VideoController | Select-Object Name, CurrentHorizontalResolution, CurrentVerticalResolution, CurrentRefreshRate, DriverVersion")
    bt_devs = _ps_json("Get-PnpDevice -Class Bluetooth -ErrorAction SilentlyContinue | Select-Object FriendlyName, Status | Select-Object -First 15")
    startup = _ps_json("Get-CimInstance Win32_StartupCommand | Select-Object Name, Command, Location | Select-Object -First 25")

    return {
        "windows": {
            "platform": platform.platform(),
            "release": platform.release(),
            "version": platform.version(),
            "hostname": platform.node(),
        },
        "volume": get_volume(),
        "brightness": get_brightness(),
        "audio_devices": audio_devs,
        "displays": displays,
        "bluetooth_devices": bt_devs,
        "startup_apps": startup,
    }


def execute_power_action(action: str) -> Dict[str, Any]:
    """Executes power actions ONLY after PermissionManager confirmation."""
    if emergency_stop.is_active():
        return {"ok": False, "error": "Emergency Stop active."}
    action = action.lower().strip()
    if action == "lock":
        ctypes.windll.user32.LockWorkStation()
        log_audit("windows_control", "power:lock", "ok")
        return {"ok": True, "action": "lock"}
    if action == "sleep":
        subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
        log_audit("windows_control", "power:sleep", "ok")
        return {"ok": True, "action": "sleep"}
    if action == "restart":
        subprocess.Popen(["shutdown", "/r", "/t", "10", "/c", "PATRIK AI authorized restart in 10s"])
        log_audit("windows_control", "power:restart", "ok")
        return {"ok": True, "action": "restart", "note": "Restart scheduled in 10 seconds."}
    if action == "shutdown":
        subprocess.Popen(["shutdown", "/s", "/t", "10", "/c", "PATRIK AI authorized shutdown in 10s"])
        log_audit("windows_control", "power:shutdown", "ok")
        return {"ok": True, "action": "shutdown", "note": "Shutdown scheduled in 10 seconds."}
    return {"ok": False, "error": f"Unknown power action '{action}'."}
