"""Open PATRIK in an Edge app window after verifying the local server is ready."""
from __future__ import annotations

import argparse
import http.client
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP_NAME = "PATRIK AI Ultimate"
DESKTOP_BUILD = "patrik-v8"
DEFAULT_PORT = 8766
STARTUP_TIMEOUT = 35


class LaunchError(Exception):
    pass


def configured_port(config_path: Path) -> int:
    try:
        settings = json.loads(config_path.read_text(encoding="utf-8-sig"))
        if not isinstance(settings, dict):
            raise ValueError
        value = settings.get("port", DEFAULT_PORT)
        if isinstance(value, str) and value.isascii() and value.isdecimal():
            value = int(value)
        if type(value) is not int or not 1 <= value <= 65535:
            raise ValueError
        return value
    except FileNotFoundError:
        return DEFAULT_PORT
    except (OSError, ValueError) as error:
        raise LaunchError(f"Cannot read the PATRIK port in {config_path}. No server was started.") from error


def find_edge() -> Path:
    # Prefer standard Microsoft Edge installations. Do not launch a guessed PATH executable.
    for name in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(name)
        if base:
            path = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if path.is_file():
                return path
    raise LaunchError("Microsoft Edge was not found in its standard locations. Use start_patrik.bat to launch PATRIK in your browser instead.")


def check_health(port: int) -> bool:
    """False only when the local port refuses a connection; no redirects or proxies."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1.2)
    try:
        conn.request("GET", "/api/healthz", headers={"Accept": "application/json", "Connection": "close"})
        response = conn.getresponse()
        if response.status == 200:
            try:
                identity = json.loads(response.read(4096))
            except (ValueError, UnicodeError):
                identity = None
            if isinstance(identity, dict) and identity.get("app") == APP_NAME and identity.get("ok") is True:
                if identity.get("desktop_build") == DESKTOP_BUILD:
                    return True
                raise LaunchError(
                    f"A different PATRIK version is already running on port {port}. "
                    "Exit that version from its tray icon or terminal, then launch again."
                )
        raise LaunchError(f"Port {port} is occupied by a different service. No process was stopped.")
    except ConnectionRefusedError:
        return False
    finally:
        conn.close()


def wait_for_server(port: int, process: subprocess.Popen, log_path: Path) -> None:
    deadline = time.monotonic() + STARTUP_TIMEOUT
    while time.monotonic() < deadline:
        if process.poll() is not None:
            if check_health(port):
                return
            raise LaunchError(f"PATRIK exited during startup. Troubleshooting log: {log_path}")
        try:
            if check_health(port):
                return
        except (TimeoutError, http.client.RemoteDisconnected, ConnectionResetError):
            # A freshly bound socket can close or not respond while the app starts.
            pass
        time.sleep(0.3)
    raise LaunchError(
        f"PATRIK did not become ready on port {port} within {STARTUP_TIMEOUT} seconds. "
        f"It was not forced closed. Troubleshooting log: {log_path}"
    )


def open_desktop_window(data: Path) -> None:
    port = configured_port(data / "config.json")
    edge = find_edge()
    existing = check_health(port)
    if not existing:
        if not (ROOT / "app.py").is_file():
            raise LaunchError("app.py is missing. Extract the complete PATRIK ZIP into one folder.")
        data.mkdir(parents=True, exist_ok=True)
        log_path = data / "desktop-launch.log"
        with log_path.open("wb") as log:
            process = subprocess.Popen(
                [sys.executable, "-u", "app.py", "--no-browser"],
                cwd=ROOT,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        wait_for_server(port, process, log_path)
    # Use the same origin as the existing Windows Hello credential, not the IPv4 alias.
    subprocess.Popen([str(edge), f"--app=http://localhost:{port}/"], cwd=ROOT)


def create_shortcut() -> None:
    try:
        from win32com.client import Dispatch
    except ImportError as error:
        raise LaunchError("Creating the optional desktop shortcut needs pywin32 from PATRIK's normal installer.") from error
    shell = Dispatch("WScript.Shell")
    desktop = Path(shell.SpecialFolders("Desktop"))
    name = desktop / "PATRIK Desktop.lnk"
    if name.exists():
        raise LaunchError(f"A shortcut already exists at {name}. Move or rename it before creating another.")
    shortcut = shell.CreateShortcut(str(name))
    shortcut.TargetPath = str(ROOT / "Launch-PATRIK.cmd")
    shortcut.WorkingDirectory = str(ROOT)
    shortcut.IconLocation = f"{ROOT / 'assets' / 'patrik.ico'},0"
    shortcut.Description = "Open PATRIK in its own desktop window"
    shortcut.Save()
    print(f"Desktop shortcut created: {name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--create-shortcut", action="store_true", help="Create an optional Windows Desktop shortcut.")
    args = parser.parse_args(argv)
    try:
        if sys.platform != "win32":
            raise LaunchError("The PATRIK desktop launcher requires Windows.")
        local_app_data = os.environ.get("LOCALAPPDATA")
        if not local_app_data:
            raise LaunchError("Windows did not provide LOCALAPPDATA; unable to find the PATRIK data directory.")
        if args.create_shortcut:
            create_shortcut()
        else:
            open_desktop_window(Path(local_app_data) / "PATRIK-AI")
        return 0
    except (LaunchError, OSError, http.client.HTTPException) as error:
        print(f"PATRIK could not open: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
