"""Global runtime state, Emergency Stop controller, and WebSocket event bus."""
from __future__ import annotations

import asyncio
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Set

from core.logger import log_audit, logger


class EmergencyStopController:
    """Thread-safe global Emergency Stop state with callbacks and deliberate resume."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active = False
        self._reason = ""
        self._triggered_by = ""
        self._triggered_at: str | None = None
        self._callbacks: List[Callable[[str], None]] = []

    def register_callback(self, cb: Callable[[str], None]) -> None:
        with self._lock:
            self._callbacks.append(cb)

    def trigger(self, reason: str = "User triggered Emergency Stop", triggered_by: str = "dashboard") -> Dict[str, Any]:
        with self._lock:
            self._active = True
            self._reason = reason
            self._triggered_by = triggered_by
            self._triggered_at = datetime.now(timezone.utc).isoformat()
            callbacks = list(self._callbacks)
        log_audit("emergency_stop", "triggered", "critical", {"reason": reason, "by": triggered_by})
        for cb in callbacks:
            try:
                cb(reason)
            except Exception as exc:
                logger.warning("Emergency stop callback failed: %s", exc)
        return self.status()

    def resume(self, confirmed_by: str = "user") -> Dict[str, Any]:
        with self._lock:
            self._active = False
            self._reason = ""
            self._triggered_by = ""
            self._triggered_at = None
        log_audit("emergency_stop", "resumed", "ok", {"by": confirmed_by})
        return self.status()

    def is_active(self) -> bool:
        with self._lock:
            return self._active

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "active": self._active,
                "reason": self._reason,
                "triggered_by": self._triggered_by,
                "triggered_at": self._triggered_at,
            }


class EventBus:
    """Broadcasts live telemetry, notifications, and agent state to connected WebSockets."""

    def __init__(self) -> None:
        self._clients: Set[Any] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def add_client(self, ws: Any) -> None:
        self._clients.add(ws)

    def remove_client(self, ws: Any) -> None:
        self._clients.discard(ws)

    async def broadcast(self, event_type: str, payload: Dict[str, Any]) -> None:
        if not self._clients:
            return
        msg = {"type": event_type, "data": payload, "ts": datetime.now(timezone.utc).isoformat()}
        dead = []
        for ws in list(self._clients):
            try:
                await ws.send_json(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._clients.discard(ws)

    def emit_sync(self, event_type: str, payload: Dict[str, Any]) -> None:
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self.broadcast(event_type, payload), self._loop)


emergency_stop = EmergencyStopController()
event_bus = EventBus()
