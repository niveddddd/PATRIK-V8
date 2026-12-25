"""Authorized Live Screen Streaming Controller with FPS, Quality & Emergency Stop."""
from __future__ import annotations

import asyncio
import base64
from typing import Any, Dict

from fastapi import WebSocket, WebSocketDisconnect

from config import load_config, save_config
from core.logger import log_audit
from core.state import emergency_stop
from modules.screen_control import capture_screen_bytes
from remote.authentication import auth_manager


class ScreenStreamManager:
    def __init__(self) -> None:
        self._active_streams = 0
        emergency_stop.register_callback(lambda _r: self.force_stop())

    def force_stop(self) -> None:
        cfg = load_config()
        if cfg.screen_sharing_approved:
            cfg.screen_sharing_approved = False
            save_config(cfg)

    def status(self) -> Dict[str, Any]:
        cfg = load_config()
        return {
            "approved": cfg.screen_sharing_approved,
            "active_streams": self._active_streams,
            "fps": cfg.stream_fps,
            "quality": cfg.stream_quality,
            "blocked_by_emergency_stop": emergency_stop.is_active(),
        }

    async def stream_websocket(self, ws: WebSocket, sid: str) -> None:
        await ws.accept()
        self._active_streams += 1
        log_audit("screen_stream", "client_connected", "ok", {"active_streams": self._active_streams})
        try:
            while True:
                if not auth_manager.validate_session(sid):
                    await ws.close(code=4401)
                    break
                cfg = load_config()
                if emergency_stop.is_active():
                    await ws.send_json({"type": "error", "error": "Emergency Stop is active."})
                    await asyncio.sleep(1.0)
                    continue
                if not cfg.screen_sharing_approved:
                    await ws.send_json({"type": "paused", "reason": "Explicit screen sharing permission is disabled."})
                    await asyncio.sleep(1.0)
                    continue

                shot = await asyncio.to_thread(capture_screen_bytes, cfg.stream_quality, 1280, "JPEG")
                if shot.get("ok"):
                    b64 = base64.b64encode(shot["bytes"]).decode("ascii")
                    await ws.send_json({
                        "type": "frame",
                        "mime": shot["mime"],
                        "width": shot["width"],
                        "height": shot["height"],
                        "active_window": shot.get("active_window", ""),
                        "data": b64,
                    })
                else:
                    await ws.send_json({"type": "paused", "reason": shot.get("error", "Capture unavailable")})

                delay = 1.0 / max(1, min(10, int(cfg.stream_fps)))
                await asyncio.sleep(delay)
        except WebSocketDisconnect:
            pass
        finally:
            self._active_streams = max(0, self._active_streams - 1)
            log_audit("screen_stream", "client_disconnected", "ok", {"active_streams": self._active_streams})


screen_stream_manager = ScreenStreamManager()
