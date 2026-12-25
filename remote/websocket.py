"""Authenticated WebSocket Telemetry & Event Stream."""
from __future__ import annotations

import asyncio
from fastapi import WebSocket, WebSocketDisconnect

from core.state import emergency_stop, event_bus
from modules.performance import performance_monitor
from modules.voice import voice_engine
from remote.authentication import auth_manager


async def handle_telemetry_ws(ws: WebSocket, sid: str) -> None:
    sess = auth_manager.validate_session(sid)
    if not sess:
        await ws.close(code=4401)
        return

    await ws.accept()
    event_bus.add_client(ws)
    try:
        while True:
            if not auth_manager.validate_session(sid):
                await ws.close(code=4401)
                break
            snap = await asyncio.to_thread(performance_monitor.snapshot, False)
            await ws.send_json({
                "type": "telemetry",
                "data": {
                    "performance": snap,
                    "emergency_stop": emergency_stop.status(),
                    "voice": voice_engine.status(),
                    "remote_sessions": len([s for s in auth_manager.active_sessions() if s["is_remote"]]),
                },
            })
            await asyncio.sleep(2.5)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        event_bus.remove_client(ws)
