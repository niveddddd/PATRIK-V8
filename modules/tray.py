"""Windows Desktop Integration: Single-Instance Mutex & System Tray Icon."""
from __future__ import annotations

import threading
import webbrowser
from pathlib import Path
from typing import Callable, Optional

from config import ASSETS_DIR, BASE_DIR, load_config
from core.logger import logger
from core.state import emergency_stop

_mutex_handle = None


def acquire_single_instance_mutex(name: str = "Global\\PATRIK_AI_ULTIMATE_SINGLETON") -> bool:
    global _mutex_handle
    try:
        import win32api
        import win32event
        import winerror

        _mutex_handle = win32event.CreateMutex(None, False, name)
        if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
            return False
        return True
    except Exception:
        return True


def _load_tray_icon():
    from PIL import Image, ImageDraw

    for candidate in (ASSETS_DIR / "patrik.ico", BASE_DIR / "patrik.ico"):
        if candidate.exists():
            try:
                return Image.open(candidate)
            except Exception:
                pass
    img = Image.new("RGBA", (64, 64), (10, 18, 32, 255))
    draw = ImageDraw.Draw(img)
    draw.ellipse((6, 6, 58, 58), outline=(34, 211, 238, 255), width=4)
    draw.ellipse((20, 20, 44, 44), fill=(59, 130, 246, 255))
    return img


class PatrikTray:
    def __init__(
        self,
        on_toggle_voice: Callable[[], None],
        on_emergency_stop: Callable[[], None],
        on_shutdown: Callable[[], None],
    ) -> None:
        self._on_toggle_voice = on_toggle_voice
        self._on_emergency_stop = on_emergency_stop
        self._on_shutdown = on_shutdown
        self._icon = None
        self._thread: Optional[threading.Thread] = None

    def notify(self, title: str, message: str) -> None:
        if self._icon:
            try:
                self._icon.notify(message[:240], title[:60])
            except Exception:
                pass

    def start(self) -> None:
        if self._thread:
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._icon:
            try:
                self._icon.stop()
            except Exception:
                pass

    def _open_dashboard(self, _icon=None, _item=None) -> None:
        cfg = load_config()
        webbrowser.open(f"http://localhost:{cfg.port}/")

    def _run(self) -> None:
        try:
            import pystray

            menu = pystray.Menu(
                pystray.MenuItem("Open PATRIK Dashboard", self._open_dashboard, default=True),
                pystray.MenuItem("Start / Stop Wake Word", lambda _i, _m: self._on_toggle_voice()),
                pystray.MenuItem("EMERGENCY STOP", lambda _i, _m: self._on_emergency_stop()),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Quit PATRIK AI", lambda _i, _m: self._quit()),
            )
            self._icon = pystray.Icon("PATRIK_AI_Ultimate", _load_tray_icon(), "PATRIK AI Ultimate", menu)
            self._icon.run()
        except Exception as exc:
            logger.warning("System tray initialization skipped: %s", exc)

    def _quit(self) -> None:
        self.stop()
        self._on_shutdown()
