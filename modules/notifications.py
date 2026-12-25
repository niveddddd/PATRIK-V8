"""Notification System with Priority Routing, Quiet Hours, WebSocket & Desktop Alerts."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Dict, Optional

from config import load_config
from core.memory import memory
from core.state import event_bus


class NotificationManager:
    def __init__(self) -> None:
        self._tray_notify_cb: Optional[Callable[[str, str], None]] = None
        self._speak_cb: Optional[Callable[[str], None]] = None

    def register_tray_notifier(self, cb: Callable[[str, str], None]) -> None:
        self._tray_notify_cb = cb

    def register_speaker(self, cb: Callable[[str], None]) -> None:
        self._speak_cb = cb

    @staticmethod
    def _in_quiet_hours() -> bool:
        cfg = load_config()
        if not cfg.quiet_hours_enabled:
            return False
        try:
            now = datetime.now().strftime("%H:%M")
            s, e = cfg.quiet_hours_start, cfg.quiet_hours_end
            if s <= e:
                return s <= now <= e
            return now >= s or now <= e
        except Exception:
            return False

    def send(self, title: str, message: str, priority: str = "info", source: str = "system") -> Dict[str, Any]:
        if priority not in ("info", "warning", "critical"):
            priority = "info"
        item = memory.add_notification(priority, title, message, source)
        event_bus.emit_sync("notification", item)

        cfg = load_config()
        quiet = self._in_quiet_hours() and priority != "critical"

        if cfg.desktop_notifications and not quiet and self._tray_notify_cb:
            try:
                self._tray_notify_cb(title, message)
            except Exception:
                pass

        if cfg.spoken_alerts and not quiet and self._speak_cb and priority in ("warning", "critical"):
            try:
                self._speak_cb(f"{title}. {message}")
            except Exception:
                pass

        return item


notifications = NotificationManager()
