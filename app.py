"""PATRIK AI Ultimate — FastAPI Backend, WebSockets, Tray & Lifecycle Orchestrator."""
from __future__ import annotations

import asyncio
import os
import signal
import sys
import threading
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from config import FRONTEND_DIR, PatrikConfig, load_config, save_config
from core.brain import SPECIALIZED_AGENTS, brain
from core.logger import log_audit, logger, read_recent_logs
from core.memory import memory
from core.permissions import permission_manager
from core.state import emergency_stop, event_bus
from engines.ollama_engine import ollama_engine
from engines.openrouter_engine import openrouter_engine
from modules.admin_helper import is_admin, list_allowed_operations
from modules.browser import BROWSER_SHOTS, browser_automation
from modules.developer import developer_workspace
from modules.file_manager import file_manager
from modules.notifications import notifications
from modules.performance import performance_monitor
from modules.scheduler import automation_center
from modules.screen_control import capture_and_analyze, capture_screen_bytes
from modules.security import security_center
from modules.system_doctor import system_doctor
from modules.tray import PatrikTray, acquire_single_instance_mutex
from modules.voice import voice_engine
from modules.wake_word import wake_word_service
from modules.wifi_sense import wifi_sense
from modules.windows_control import (
    close_application,
    control_window,
    discover_installed_apps,
    execute_power_action,
    get_active_window_info,
    get_system_settings_info,
    input_action,
    launch_application,
    list_running_apps,
    list_windows,
    restart_application,
    set_brightness,
    set_volume,
)
from remote.authentication import auth_manager
from remote.streaming import screen_stream_manager
from remote.websocket import handle_telemetry_ws

_uvicorn_server: Optional[uvicorn.Server] = None
_tray: Optional[PatrikTray] = None


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "127.0.0.1"


def _is_localhost(ip: str) -> bool:
    return ip in ("127.0.0.1", "::1", "localhost", "testclient")


def _require_auth(request: Request, check_csrf: bool = True) -> Dict[str, Any]:
    ip = _client_ip(request)
    cfg = load_config()
    if not _is_localhost(ip):
        raise HTTPException(status_code=403, detail="Remote access is disabled on this laptop.")

    sid = request.cookies.get("patrik_sid")
    sess = auth_manager.validate_session(sid)
    if not sess:
        raise HTTPException(status_code=401, detail="Authentication required.")

    if check_csrf and request.method in ("POST", "PUT", "DELETE", "PATCH"):
        csrf = request.headers.get("X-CSRF", "")
        if csrf != sess["csrf"]:
            raise HTTPException(status_code=403, detail="Invalid CSRF token.")
    return sess


async def _session_control():
    from config import DATA_DIR
    import os
    pid = os.getpid()
    marker = DATA_DIR / "session.pid"
    signal_file = DATA_DIR / f"stop-{pid}"
    signal_file.unlink(missing_ok=True)
    marker.write_text(str(pid))
    try:
        while not signal_file.exists():
            await asyncio.sleep(1)
        signal_file.unlink(missing_ok=True)
        _shutdown_gracefully()
    finally:
        marker.unlink(missing_ok=True)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    loop = asyncio.get_running_loop()
    event_bus.set_loop(loop)
    notifications.register_speaker(lambda txt: voice_engine.speak(txt))
    def respond_to_voice(cmd: str) -> None:
        result = brain.process_instruction(cmd, conversation_id="voice")
        if emergency_stop.is_active() or load_config().mic_muted:
            return
        reply = result.get("reply", "").strip()
        if not result.get("ok") or not reply:
            voice_engine.speak("I couldn't complete that. Please check the dashboard.")
        elif result.get("plan") or len(reply) > 420 or result.get("fallback_from"):
            voice_engine.speak("I've put the details on your dashboard.")
        else:
            voice_engine.speak(reply)

    wake_word_service.set_callback(respond_to_voice)
    automation_center.start()
    from modules.engineer_plus import start_monitor, stop_monitor
    start_monitor()

    if _tray:
        notifications.register_tray_notifier(_tray.notify)
        _tray.start()

    cfg = load_config()
    if cfg.wake_word_enabled:
        wake_word_service.start()

    log_audit("app", "startup", "ok", {"version": _app.version, "admin": is_admin()})
    control = asyncio.create_task(_session_control()) if _uvicorn_server else None
    if control:
        phone_bridge.start()
    yield
    if control:
        await asyncio.to_thread(phone_bridge.shutdown)
        control.cancel()
        await asyncio.gather(control, return_exceptions=True)
    wake_word_service.stop(persist=False)
    stop_monitor()
    automation_center.shutdown()
    voice_engine.stop_all()
    if _tray:
        _tray.stop()
    log_audit("app", "shutdown", "ok")


app = FastAPI(title="PATRIK AI Ultimate", version="8.0.0", lifespan=lifespan)

if (FRONTEND_DIR / "static").exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR / "static")), name="static")


# --- Request Models ---
class LoginBody(BaseModel):
    password: Optional[str] = None
    device_token: Optional[str] = None


class PairBody(BaseModel):
    pairing_code: str
    device_name: str = "Android Phone"


class ChatBody(BaseModel):
    message: str
    conversation_id: str = "default"
    mode: Optional[str] = None
    speak_reply: bool = False


class OpenRouterKeyBody(BaseModel):
    api_key: str


class AppLaunchBody(BaseModel):
    app_name: str
    args: List[str] = []


class AppCloseBody(BaseModel):
    pid: Optional[int] = None
    name: Optional[str] = None


class WindowControlBody(BaseModel):
    title: str
    action: str
    width: Optional[int] = None
    height: Optional[int] = None


class InputBody(BaseModel):
    kind: str
    payload: Dict[str, Any] = {}


class VolumeBody(BaseModel):
    level_pct: Optional[int] = None
    mute: Optional[bool] = None


class BrightnessBody(BaseModel):
    level_pct: int


class PowerBody(BaseModel):
    action: str


class RepairBody(BaseModel):
    repair_id: str


class FileCreateBody(BaseModel):
    path: str
    content: str = ""
    overwrite: bool = False


class FileMoveBody(BaseModel):
    src: str
    dst: str
    copy_only: bool = False


class FilePathBody(BaseModel):
    path: str
    confirmed: bool = False


class DevProjectBody(BaseModel):
    workspace: str
    project_name: str
    template: str = "python"


class DevFileEditBody(BaseModel):
    file_path: str
    content: str


class DevWorkspaceBody(BaseModel):
    workspace: str
    target: str = ""


class BrowserUrlBody(BaseModel):
    url: str
    capture_screenshot: bool = True


class BrowserSearchBody(BaseModel):
    query: str


class BrowserFormBody(BaseModel):
    url: str
    fields: Dict[str, str]
    submit_selector: str


class ScheduleBody(BaseModel):
    id: Optional[str] = None
    name: str
    job_type: str
    spec: str
    enabled: bool = True
    params: Dict[str, Any] = {}


class NoteBody(BaseModel):
    title: str
    content: str
    tags: str = ""


class PreferenceBody(BaseModel):
    key: str
    value: str


class ScreenPermBody(BaseModel):
    approved: bool
    fps: Optional[int] = None
    quality: Optional[int] = None


# --- Health & Frontend Routes ---
@app.get("/api/healthz")
def healthz():
    return {"ok": True, "app": "PATRIK AI Ultimate", "desktop_build": "patrik-v8", "emergency_stop": emergency_stop.is_active()}


@app.get("/manifest.json")
def pwa_manifest():
    p = FRONTEND_DIR / "manifest.json"
    if p.exists():
        return FileResponse(str(p), media_type="application/manifest+json")
    return JSONResponse({"name": "PATRIK AI Ultimate"})


@app.get("/sw.js")
def pwa_sw():
    p = FRONTEND_DIR / "sw.js"
    if p.exists():
        return FileResponse(str(p), media_type="application/javascript")
    return Response("", media_type="application/javascript")


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    ip = _client_ip(request)
    cfg = load_config()
    if not _is_localhost(ip):
        return HTMLResponse("<h1>403 - Remote Access Disabled</h1><p>This build permits local access only.</p>", status_code=403)
    p = FRONTEND_DIR / "login.html"
    if p.exists():
        return HTMLResponse(p.read_text(encoding="utf-8"), headers={"Cache-Control": "no-store"})
    return HTMLResponse("<h1>PATRIK AI Login</h1>")


@app.get("/", response_class=HTMLResponse)
def dashboard_page(request: Request):
    ip = _client_ip(request)
    cfg = load_config()
    if not _is_localhost(ip):
        return HTMLResponse("<h1>403 - Remote Access Disabled</h1>", status_code=403)
    sid = request.cookies.get("patrik_sid")
    if not auth_manager.validate_session(sid):
        return RedirectResponse("/login", status_code=302)
    p = FRONTEND_DIR / "index.html"
    if p.exists():
        return HTMLResponse(p.read_text(encoding="utf-8"), headers={"Cache-Control": "no-store"})
    return HTMLResponse("<h1>PATRIK AI Dashboard</h1>")


# --- Authentication & Remote Control ---
@app.post("/api/auth/login")
def api_login(body: LoginBody, request: Request):
    ip = _client_ip(request)
    cfg = load_config()
    if not _is_localhost(ip):
        raise HTTPException(status_code=403, detail="Remote access disabled.")
    ua = request.headers.get("User-Agent", "")
    if body.device_token:
        raise HTTPException(status_code=403, detail="Device-token login disabled in this local-only preview.")
    res = auth_manager.login_with_password(body.password or "", ip, ua)
    if not res.get("ok"):
        status = 503 if res.get("setup_unavailable") else (429 if res.get("rate_limited") else 401)
        return JSONResponse(res, status_code=status)

    sess = res["session"]
    resp = JSONResponse({"ok": True, "csrf": sess["csrf"],  "is_remote": sess["is_remote"]})
    resp.set_cookie("patrik_sid", sess["sid"], httponly=True, samesite="lax", max_age=cfg.session_ttl_minutes * 60)
    return resp


@app.post("/api/auth/pair")
def api_pair(body: PairBody, request: Request):
    ip = _client_ip(request)
    cfg = load_config()
    if not _is_localhost(ip):
        raise HTTPException(status_code=403, detail="Remote access disabled.")
    raise HTTPException(status_code=403, detail="Phone pairing disabled in this local-only preview.")


@app.post("/api/auth/logout")
def api_logout(request: Request):
    sid = request.cookies.get("patrik_sid")
    if sid:
        auth_manager.revoke_session(sid)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("patrik_sid")
    return resp


@app.get("/api/auth/me")
def api_me(request: Request):
    sess = _require_auth(request, check_csrf=False)
    return {
        "ok": True,
        "csrf": sess["csrf"],
        
        "is_remote": sess["is_remote"],
        "ip": sess["ip"],
        "expires_at": sess["expires_at"],
        "active_remote_sessions": len([s for s in auth_manager.active_sessions() if s["is_remote"]]),
    }


@app.get("/api/auth/local-setup-hint")
def api_local_hint(request: Request):
    if not _is_localhost(_client_ip(request)):
        raise HTTPException(status_code=403, detail="Localhost only.")
    return {"has_initial_hint": False, "hint": ""}


@app.post("/api/auth/password")
def api_set_password(body: Dict[str, str], request: Request):
    _require_auth(request)
    return auth_manager.set_password(body.get("password", ""))


# Optional Windows Hello: password plus a verified platform credential.
# Password-only login remains the explicit recovery path.
def _guardian_origin(request: Request) -> str:
    if not _is_localhost(_client_ip(request)):
        raise HTTPException(403, "Local access only.")
    origin = f"http://localhost:{load_config().port}"
    if request.headers.get("origin") != origin or request.headers.get("host") != f"localhost:{load_config().port}":
        raise HTTPException(403, "Open PATRIK at " + origin + " for Windows Hello verification.")
    return origin


def _guardian_password(password: str, request: Request):
    result = auth_manager.login_with_password(password, _client_ip(request), "Guardian password check")
    if not result.get("ok"):
        raise HTTPException(429 if result.get("rate_limited") else 401, result.get("error", "Password verification failed."))
    auth_manager.revoke_session(result["session"]["sid"])


def _guardian_call(fn, *args):
    try:
        return fn(*args)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


from PhoneLink.trusted import bridge as phone_bridge, routes as phone_routes
app.include_router(phone_routes(_require_auth))
from remote.google_login import routes as google_routes
app.include_router(google_routes(_require_auth, _guardian_password))

@app.get("/api/guardian/status")
def api_guardian_status(request: Request):
    _require_auth(request, check_csrf=False)
    from remote import guardian
    return guardian.status()


@app.post("/api/guardian/enroll/start")
def api_guardian_enroll_start(body: Dict[str, Any], request: Request):
    sess = _require_auth(request)
    _guardian_origin(request)
    _guardian_password(str(body.get("password", "")), request)
    from remote import guardian
    return _guardian_call(guardian.begin_registration, sess["sid"])


@app.post("/api/guardian/enroll/finish")
def api_guardian_enroll_finish(body: Dict[str, Any], request: Request):
    sess = _require_auth(request)
    origin = _guardian_origin(request)
    from remote import guardian
    return _guardian_call(guardian.finish_registration, sess["sid"], str(body.get("ticket", "")), body.get("credential") or {}, origin)


@app.post("/api/guardian/remove")
def api_guardian_remove(body: Dict[str, Any], request: Request):
    _require_auth(request)
    _guardian_origin(request)
    _guardian_password(str(body.get("password", "")), request)
    from remote import guardian
    return _guardian_call(guardian.remove)


@app.post("/api/guardian/login/start")
def api_guardian_login_start(body: Dict[str, Any], request: Request):
    _guardian_origin(request)
    _guardian_password(str(body.get("password", "")), request)
    from remote import guardian
    return _guardian_call(guardian.begin_authentication)


@app.post("/api/guardian/login/finish")
def api_guardian_login_finish(body: Dict[str, Any], request: Request):
    origin = _guardian_origin(request)
    from remote import guardian
    _guardian_call(guardian.finish_authentication, str(body.get("ticket", "")), body.get("credential") or {}, origin)
    sess = auth_manager._create_session(_client_ip(request), request.headers.get("User-Agent", ""), "password_plus_guardian")["session"]
    resp = JSONResponse({"ok": True, "csrf": sess["csrf"]})
    resp.set_cookie("patrik_sid", sess["sid"], httponly=True, samesite="strict", max_age=load_config().session_ttl_minutes * 60)
    return resp


# Local, authenticated webcam matching. Never creates sessions or grants privileges.
@app.get("/api/camera/match/status")
def api_camera_match_status(request: Request):
    _require_auth(request, check_csrf=False)
    from modules import webcam_match
    return webcam_match.status()


@app.post("/api/camera/match/{action}")
async def api_camera_match(action: str, request: Request):
    _require_auth(request)
    if emergency_stop.is_active():
        raise HTTPException(409, "Emergency Stop active.")
    if action not in ("enroll", "verify", "remove"):
        raise HTTPException(404, "Unknown camera action.")
    # Bound image uploads before parsing; no files, logs or network forwarding.
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 1100000:
            raise HTTPException(413, "Webcam request too large.")
        raw.extend(chunk)
    import json
    from starlette.concurrency import run_in_threadpool
    from modules import webcam_match
    try:
        body = json.loads(raw)
        if not isinstance(body, dict): raise ValueError("Invalid request.")
        if action in ("enroll", "remove"):
            await run_in_threadpool(_guardian_password, str(body.get("password", "")), request)
        if emergency_stop.is_active(): raise HTTPException(409, "Emergency Stop active.")
        if action == "remove": return await run_in_threadpool(webcam_match.remove)
        fn = webcam_match.enroll if action == "enroll" else webcam_match.verify
        return await run_in_threadpool(fn, body.get("frames"))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "Face matching unavailable. Check model files and Windows dependencies.") from None


@app.post("/api/guardian/voice/listen")
def api_guardian_voice_listen(request: Request):
    _require_auth(request)
    if emergency_stop.is_active() or load_config().mic_muted:
        raise HTTPException(409, "Microphone muted or Emergency Stop active.")
    if load_config().wake_word_enabled or voice_engine.status().get("listening") or voice_engine.is_speaking():
        raise HTTPException(409, "Disable wake word and stop other voice activity before listening.")
    from modules.guardian_voice import recognize_windows
    result = recognize_windows()
    if emergency_stop.is_active() or load_config().mic_muted:
        return {"ok": False, "error": "Voice capture cancelled; transcript discarded."}
    return result


@app.get("/api/remote/status")
def api_remote_status(request: Request):
    _require_auth(request, check_csrf=False)
    return {
        "tailscale": auth_manager.tailscale_info(),
        "remote_supported": False,
        "effective_bind_host": "127.0.0.1",
        "devices": memory.list_devices(),
        "active_sessions": auth_manager.active_sessions(),
    }


@app.post("/api/remote/toggle")
def api_remote_toggle(body: Dict[str, Any], request: Request):
    _require_auth(request)
    cfg = load_config()
    enabled = bool(body.get("enabled", False))
    if enabled:
        raise HTTPException(status_code=403, detail="Remote access disabled in this safety patch.")
    cfg.remote_enabled = enabled
    cfg.bind_host = "0.0.0.0" if enabled else "127.0.0.1"
    save_config(cfg)
    log_audit("remote", "toggle", "ok", {"remote_enabled": enabled, "bind_host": cfg.bind_host})
    return {
        "ok": True,
        "remote_enabled": cfg.remote_enabled,
        "bind_host": cfg.bind_host,
        "restart_note": "Local-only access remains active.",
    }


@app.post("/api/remote/pairing-code")
def api_pairing_code(body: Dict[str, str], request: Request):
    _require_auth(request)
    raise HTTPException(status_code=403, detail="Phone pairing disabled in this local-only preview.")


@app.post("/api/remote/devices/{device_id}/revoke")
def api_revoke_device(device_id: str, request: Request):
    _require_auth(request)
    return {"ok": memory.revoke_device(device_id)}


# --- WebSockets ---
def _local_ws_session(ws: WebSocket):
    host = ws.headers.get("host", "")
    origin = ws.headers.get("origin", "")
    if not ws.client or not _is_localhost(ws.client.host) or origin not in (f"http://{host}", f"https://{host}"):
        return None
    sid = ws.cookies.get("patrik_sid")
    sess = auth_manager.validate_session(sid)
    return sid if sess and not sess.get("is_remote") else None

@app.websocket("/ws/telemetry")
async def ws_telemetry(ws: WebSocket):
    sid = _local_ws_session(ws)
    if not sid:
        await ws.close(code=4401)
        return
    await handle_telemetry_ws(ws, sid)


@app.websocket("/ws/screen")
async def ws_screen(ws: WebSocket):
    sid = _local_ws_session(ws)
    if not sid:
        await ws.close(code=4401)
        return
    await screen_stream_manager.stream_websocket(ws, sid)


# --- AI Command Center ---
@app.get("/api/ai/status")
def api_ai_status(request: Request):
    _require_auth(request, check_csrf=False)
    return brain.provider_status()


@app.post("/api/ai/chat")
def api_ai_chat(body: ChatBody, request: Request):
    _require_auth(request)
    res = brain.process_instruction(body.message, conversation_id=body.conversation_id, mode=body.mode)
    if body.speak_reply and res.get("reply"):
        voice_engine.speak(res["reply"])
    return res


@app.post("/api/ai/health-brief")
def api_ai_health_brief(request: Request):
    _require_auth(request)
    from modules.health_explainer import build_health_brief
    sample = performance_monitor.snapshot(include_battery_health=False, include_top_processes=False)
    return build_health_brief(sample, load_config(), ollama_engine)


@app.post("/api/ai/openrouter-key")
def api_set_or_key(body: OpenRouterKeyBody, request: Request):
    _require_auth(request)
    if not body.api_key.strip():
        openrouter_engine.delete_key()
        return {"ok": True, "configured": False}
    ok = openrouter_engine.set_key(body.api_key)
    return {"ok": ok, "configured": openrouter_engine.has_key(), "error": "" if ok else "Could not store the OpenRouter key in the credential store."}


@app.get("/api/ai/history")
def api_ai_history(request: Request, conversation_id: str = "default"):
    _require_auth(request, check_csrf=False)
    return {"messages": memory.get_messages(conversation_id, 80)}


@app.post("/api/ai/reset")
def api_ai_reset(request: Request, conversation_id: str = "default"):
    _require_auth(request)
    memory.reset_conversation(conversation_id)
    return {"ok": True}


@app.get("/api/ai/tasks")
def api_ai_tasks(request: Request):
    _require_auth(request, check_csrf=False)
    return {"tasks": memory.list_tasks(50), "agents": SPECIALIZED_AGENTS}


# --- Voice Assistant ---
@app.get("/api/voice/status")
def api_voice_status(request: Request):
    _require_auth(request, check_csrf=False)
    return {
        "voice": voice_engine.status(),
        "wake_word": wake_word_service.status(),
        "timeout": load_config().listening_timeout_sec,
        "microphones": voice_engine.list_microphones(),
        "tts_voices": voice_engine.list_tts_voices(),
    }


@app.post("/api/voice/listen")
def api_voice_listen(body: Dict[str, Any], request: Request):
    _require_auth(request)
    heard = voice_engine.listen_once(timeout_sec=body.get("timeout_sec"), language=body.get("language"))
    if heard.get("ok") and heard.get("text") and body.get("execute", True):
        ai_res = brain.process_instruction(heard["text"], conversation_id="voice")
        if body.get("speak_reply", True) and ai_res.get("reply"):
            voice_engine.speak(ai_res["reply"])
        return {"ok": True, "stt": heard, "ai": ai_res}
    return heard


@app.post("/api/voice/transcribe-audio")
async def api_voice_upload(request: Request, audio: UploadFile = File(...), execute: bool = Form(True), language: str = Form("auto")):
    _require_auth(request)
    raw = await audio.read()
    stt = voice_engine.transcribe_bytes(raw, language=language)
    if stt.get("ok") and stt.get("text") and execute:
        ai_res = brain.process_instruction(stt["text"], conversation_id="mobile_voice")
        return {"ok": True, "stt": stt, "ai": ai_res}
    return stt


@app.post("/api/voice/speak")
def api_voice_speak(body: Dict[str, str], request: Request):
    _require_auth(request)
    return voice_engine.speak(body.get("text", ""))


@app.post("/api/voice/stop-speaking")
def api_voice_stop(request: Request):
    _require_auth(request)
    voice_engine.stop_speaking()
    return {"ok": True}


@app.post("/api/v2/voice/preferences")
def voice_preferences(request: Request, body: dict):
    _require_auth(request)
    device = body.get("device")
    if device is not None and (type(device) is not int or device < 0 or
            not any(m.get("index") == device for m in voice_engine.list_microphones())):
        raise HTTPException(422,"Input device unavailable")
    sensitivity, timeout = body.get("sensitivity"), body.get("timeout")
    if (type(sensitivity) not in (float,int) or not .1 <= sensitivity <= .95 or
            type(timeout) is not int or not 2 <= timeout <= 20):
        raise HTTPException(422,"Invalid sensitivity or listening timeout")
    cfg = load_config()
    changed = cfg.mic_device_index != device
    cfg.mic_device_index = device
    cfg.wake_word_sensitivity = sensitivity
    cfg.listening_timeout_sec = timeout
    save_config(cfg)
    if changed and wake_word_service.status()["enabled"]:
        wake_word_service.stop(persist=False)
        if wake_word_service._thread:
            wake_word_service._thread.join(timeout=2)
        if not wake_word_service.start().get("ok"):
            raise HTTPException(409,"Device saved. Enable wake word again when the previous listener closes.")
    return {"ok":True}


@app.post("/api/voice/mute")
def api_voice_mute(body: Dict[str, bool], request: Request):
    _require_auth(request)
    return voice_engine.set_mute(bool(body.get("muted", False)))


@app.post("/api/voice/wake-word")
def api_wake_word_toggle(body: Dict[str, bool], request: Request):
    _require_auth(request)
    return wake_word_service.start() if body.get("enabled") else wake_word_service.stop()


# --- Performance & System Doctor ---
@app.get("/api/performance/snapshot")
def api_perf_snapshot(request: Request):
    _require_auth(request, check_csrf=False)
    return performance_monitor.snapshot(include_battery_health=False)


@app.get("/api/performance/battery-health")
def api_battery_health(request: Request):
    _require_auth(request, check_csrf=False)
    return performance_monitor.get_battery_health(force_refresh=True)


@app.get("/api/studio/health")
def api_studio_health(request: Request):
    _require_auth(request, check_csrf=False)
    from modules.engineer_plus import history
    return history()


@app.get("/api/performance/history")
def api_perf_history(request: Request):
    _require_auth(request, check_csrf=False)
    return {"history": memory.get_health_history(120)}


@app.get("/api/performance/processes")
def api_perf_procs(request: Request):
    _require_auth(request, check_csrf=False)
    return {"processes": performance_monitor.top_processes(30)}


@app.get("/api/doctor/diagnostics")
def api_doctor_diag(request: Request):
    _require_auth(request, check_csrf=False)
    return system_doctor.run_diagnostics()


@app.get("/api/doctor/repairs")
def api_doctor_repairs(request: Request):
    _require_auth(request, check_csrf=False)
    return {"catalog": system_doctor.REPAIR_CATALOG, "reports": memory.list_repair_reports(30)}


@app.post("/api/doctor/repair")
def api_doctor_run_repair(body: RepairBody, request: Request):
    _require_auth(request)
    return system_doctor.execute_repair(body.repair_id)


# --- Wi-Fi Sense ---
@app.get("/api/network/diagnostics")
def api_net_diag(request: Request):
    _require_auth(request, check_csrf=False)
    return wifi_sense.diagnostics()


@app.post("/api/network/flush-dns")
def api_net_flush(request: Request):
    _require_auth(request)
    return wifi_sense.flush_dns_and_verify()


# --- Windows Control ---
@app.get("/api/windows/apps")
def api_win_apps(request: Request, q: str = ""):
    _require_auth(request, check_csrf=False)
    return {"installed": discover_installed_apps(q, 80), "running": list_running_apps(40)}


@app.post("/api/windows/app/launch")
def api_win_launch(body: AppLaunchBody, request: Request):
    _require_auth(request)
    return launch_application(body.app_name, body.args)


@app.post("/api/windows/app/close")
def api_win_close(body: AppCloseBody, request: Request):
    _require_auth(request)
    return close_application(pid=body.pid, name=body.name)


@app.post("/api/windows/app/restart")
def api_win_restart(body: Dict[str, str], request: Request):
    _require_auth(request)
    return restart_application(body.get("name", ""))


@app.get("/api/windows/windows")
def api_win_windows(request: Request):
    _require_auth(request, check_csrf=False)
    return {"active": get_active_window_info(), "windows": list_windows()}


@app.post("/api/windows/window/control")
def api_win_ctl(body: WindowControlBody, request: Request):
    _require_auth(request)
    return control_window(body.title, body.action, body.width, body.height)


@app.post("/api/windows/input")
def api_win_input(body: InputBody, request: Request):
    _require_auth(request)
    return input_action(body.kind, body.payload)


@app.get("/api/windows/settings")
def api_win_settings(request: Request):
    _require_auth(request, check_csrf=False)
    return get_system_settings_info()


@app.post("/api/windows/volume")
def api_win_volume(body: VolumeBody, request: Request):
    _require_auth(request)
    return set_volume(body.level_pct, body.mute)


@app.post("/api/windows/brightness")
def api_win_brightness(body: BrightnessBody, request: Request):
    _require_auth(request)
    return set_brightness(body.level_pct)


@app.post("/api/windows/power")
def api_win_power(body: PowerBody, request: Request):
    _require_auth(request)
    req = permission_manager.request_approval(
        action_name=f"power_{body.action}",
        level=2,
        risk="confirm",
        summary=f"Execute Windows power action '{body.action}' (may interrupt active work)?",
        params={"action": body.action},
        executor_fn=lambda: execute_power_action(body.action),
    )
    return {"ok": True, "requires_approval": True, "approval_request": req}


# --- Live Screen & Vision ---
@app.get("/api/screen/status")
def api_screen_status(request: Request):
    _require_auth(request, check_csrf=False)
    return screen_stream_manager.status()


@app.post("/api/screen/permission")
def api_screen_perm(body: ScreenPermBody, request: Request):
    _require_auth(request)
    cfg = load_config()
    cfg.screen_sharing_approved = body.approved
    if body.fps is not None:
        cfg.stream_fps = max(1, min(10, int(body.fps)))
    if body.quality is not None:
        cfg.stream_quality = max(25, min(95, int(body.quality)))
    save_config(cfg)
    log_audit("screen", "permission_updated", "ok", {"approved": cfg.screen_sharing_approved})
    return screen_stream_manager.status()


@app.get("/api/screen/snapshot")
def api_screen_snapshot(request: Request):
    sess = _require_auth(request, check_csrf=False)
    cfg = load_config()
    if sess["is_remote"] and not cfg.screen_sharing_approved:
        raise HTTPException(status_code=403, detail="Explicit screen sharing permission is required for remote viewing.")
    shot = capture_screen_bytes(quality=cfg.stream_quality, max_width=1440, fmt="JPEG")
    if not shot.get("ok"):
        return JSONResponse(shot, status_code=409)
    return Response(content=shot["bytes"], media_type=shot["mime"])


@app.post("/api/screen/analyze")
def api_screen_analyze(body: Dict[str, str], request: Request):
    _require_auth(request)
    if emergency_stop.is_active():
        raise HTTPException(status_code=409, detail="Emergency Stop active.")
    return capture_and_analyze(body.get("prompt", "Extract visible text and summarize UI."))


# --- File Manager ---
@app.get("/api/files/browse")
def api_files_browse(request: Request, directory: Optional[str] = None, ext: str = ""):
    _require_auth(request, check_csrf=False)
    try:
        return file_manager.browse(directory, ext)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.get("/api/files/search")
def api_files_search(request: Request, query: str = "", directory: Optional[str] = None, ext: str = ""):
    _require_auth(request, check_csrf=False)
    try:
        return file_manager.search(query, directory, ext)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.get("/api/files/preview")
def api_files_preview(request: Request, path: str):
    _require_auth(request, check_csrf=False)
    try:
        return file_manager.preview(path)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.get("/api/files/storage")
def api_files_storage(request: Request, directory: Optional[str] = None):
    _require_auth(request, check_csrf=False)
    try:
        return file_manager.storage_analysis(directory)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/files/create")
def api_files_create(body: FileCreateBody, request: Request):
    _require_auth(request)
    try:
        return file_manager.create_file(body.path, body.content, body.overwrite)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/files/move")
def api_files_move(body: FileMoveBody, request: Request):
    _require_auth(request)
    try:
        return file_manager.rename_or_move(body.src, body.dst, body.copy_only)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/files/delete")
def api_files_delete(body: FilePathBody, request: Request):
    _require_auth(request)
    try:
        return file_manager.delete_to_recycle_bin(body.path, body.confirmed)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/files/backup")
def api_files_backup(body: FilePathBody, request: Request):
    _require_auth(request)
    try:
        return file_manager.backup_path(body.path)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/files/upload")
async def api_files_upload(request: Request, directory: str = Form(...), file: UploadFile = File(...)):
    _require_auth(request)
    try:
        target_dir = file_manager._ensure_authorized(directory)
        dest = file_manager._ensure_authorized(str(target_dir / Path(file.filename or "upload.bin").name))
        dest.write_bytes(await file.read())
        return {"ok": True, "path": str(dest)}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.get("/api/files/download")
def api_files_download(request: Request, path: str):
    _require_auth(request, check_csrf=False)
    try:
        p = file_manager._ensure_authorized(path)
        if not p.exists() or not p.is_file():
            raise HTTPException(status_code=404, detail="File not found")
        return FileResponse(str(p), filename=p.name)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


# --- Developer Workspace ---
@app.get("/api/dev/workspaces")
def api_dev_workspaces(request: Request):
    _require_auth(request, check_csrf=False)
    cfg = load_config()
    return {"workspaces": cfg.dev_workspaces, "history": memory.list_dev_history(40)}


@app.post("/api/dev/project")
def api_dev_project(body: DevProjectBody, request: Request):
    _require_auth(request)
    try:
        return developer_workspace.create_project(body.workspace, body.project_name, body.template)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/dev/analyze")
def api_dev_analyze(body: Dict[str, str], request: Request):
    _require_auth(request)
    return developer_workspace.analyze_file(body.get("file_path", ""))


@app.post("/api/dev/preview-edit")
def api_dev_preview(body: DevFileEditBody, request: Request):
    _require_auth(request)
    return developer_workspace.preview_edit(body.file_path, body.content)


@app.post("/api/dev/apply-edit")
def api_dev_apply(body: DevFileEditBody, request: Request):
    _require_auth(request)
    return developer_workspace.apply_edit(body.file_path, body.content)


@app.post("/api/dev/git-status")
def api_dev_git(body: DevWorkspaceBody, request: Request):
    _require_auth(request)
    try:
        return developer_workspace.git_status(body.workspace)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/dev/run-tests")
def api_dev_tests(body: DevWorkspaceBody, request: Request):
    _require_auth(request)
    try:
        return developer_workspace.run_tests(body.workspace, body.target)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/dev/deps")
def api_dev_deps(body: DevWorkspaceBody, request: Request):
    _require_auth(request)
    try:
        return developer_workspace.inspect_dependencies(body.workspace)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@app.post("/api/dev/install-package")
def api_dev_pip(body: Dict[str, str], request: Request):
    _require_auth(request)
    return developer_workspace.install_package(body.get("package", ""))


# --- Browser Automation ---
@app.post("/api/browser/open")
def api_browser_open(body: BrowserUrlBody, request: Request):
    _require_auth(request)
    return browser_automation.open_and_extract(body.url, body.capture_screenshot)


@app.post("/api/browser/search")
def api_browser_search(body: BrowserSearchBody, request: Request):
    _require_auth(request)
    return browser_automation.search_web(body.query)


@app.post("/api/browser/submit-form")
def api_browser_form(body: BrowserFormBody, request: Request):
    _require_auth(request)
    return browser_automation.submit_form_gated(body.url, body.fields, body.submit_selector)


@app.get("/api/browser/screenshot/{filename}")
def api_browser_shot(filename: str, request: Request):
    _require_auth(request, check_csrf=False)
    safe = Path(filename).name
    p = BROWSER_SHOTS / safe
    if not p.exists():
        raise HTTPException(status_code=404, detail="Screenshot not found")
    return FileResponse(str(p), media_type="image/png")


# --- Security Center, Permissions, Emergency Stop ---
@app.get("/api/security/overview")
def api_security_overview(request: Request):
    _require_auth(request, check_csrf=False)
    return security_center.overview()


@app.post("/api/security/defender-scan")
def api_security_scan(request: Request):
    _require_auth(request)
    return security_center.trigger_defender_quick_scan()


@app.get("/api/permissions/status")
def api_perm_status(request: Request):
    _require_auth(request, check_csrf=False)
    cfg = load_config()
    return {
        "is_admin": is_admin(),
        "allowed_admin_operations": list_allowed_operations(),
        "pending": permission_manager.list_pending(),
        "preapproved_level3": cfg.preapproved_level3_actions,
        "history": memory.list_permission_logs(80),
    }


@app.post("/api/permissions/{req_id}/approve")
def api_perm_approve(req_id: str, body: Dict[str, Any], request: Request):
    _require_auth(request)
    return permission_manager.approve(req_id, preapprove_level3=bool(body.get("preapprove_level3", False)))


@app.post("/api/permissions/{req_id}/deny")
def api_perm_deny(req_id: str, body: Dict[str, Any], request: Request):
    _require_auth(request)
    return permission_manager.deny(req_id, reason=body.get("reason", "Denied by user"))


@app.post("/api/permissions/revoke")
def api_perm_revoke(body: Dict[str, str], request: Request):
    _require_auth(request)
    return permission_manager.revoke_preapproval(body.get("action", ""))


@app.get("/api/emergency/status")
def api_estop_status(request: Request):
    _require_auth(request, check_csrf=False)
    return emergency_stop.status()


@app.post("/api/emergency/trigger")
def api_estop_trigger(body: Dict[str, str], request: Request):
    _require_auth(request)
    return emergency_stop.trigger(body.get("reason", "User pressed Emergency Stop"), body.get("by", "dashboard"))


@app.post("/api/emergency/resume")
def api_estop_resume(request: Request):
    _require_auth(request)
    res = emergency_stop.resume("user")
    automation_center.resume_all()
    return res


# --- Automation, Memory, Notifications, Logs, Settings, About ---
@app.get("/api/schedules")
def api_schedules(request: Request):
    _require_auth(request, check_csrf=False)
    return {"schedules": memory.list_schedules(), "runs": memory.list_schedule_runs(50)}


@app.post("/api/schedules")
def api_schedules_upsert(body: ScheduleBody, request: Request):
    _require_auth(request)
    return automation_center.create_or_update(body.name, body.job_type, body.spec, body.enabled, body.params, body.id)


@app.post("/api/schedules/{task_id}/toggle")
def api_schedules_toggle(task_id: str, body: Dict[str, bool], request: Request):
    _require_auth(request)
    return automation_center.toggle(task_id, bool(body.get("enabled", True)))


@app.post("/api/schedules/{task_id}/run")
def api_schedules_run(task_id: str, request: Request):
    _require_auth(request)
    return automation_center.run_now(task_id)


@app.delete("/api/schedules/{task_id}")
def api_schedules_del(task_id: str, request: Request):
    _require_auth(request)
    return automation_center.remove(task_id)


@app.get("/api/memory/overview")
def api_memory_overview(request: Request):
    _require_auth(request, check_csrf=False)
    return {
        "integrity": memory.integrity_check(),
        "preferences": memory.get_preferences(),
        "notes": memory.list_notes(100),
        "tasks": memory.list_tasks(40),
    }


@app.get("/api/memory/search")
def api_memory_search(request: Request, q: str = ""):
    _require_auth(request, check_csrf=False)
    return {"results": memory.search_memory(q)}


@app.post("/api/memory/note")
def api_memory_note(body: NoteBody, request: Request):
    _require_auth(request)
    nid = memory.add_note(body.title, body.content, body.tags)
    return {"ok": True, "id": nid}


@app.delete("/api/memory/note/{note_id}")
def api_memory_note_del(note_id: str, request: Request):
    _require_auth(request)
    return {"ok": memory.delete_note(note_id)}


@app.post("/api/memory/preference")
def api_memory_pref(body: PreferenceBody, request: Request):
    _require_auth(request)
    try:
        memory.set_preference(body.key, body.value, "explicit_ui")
        return {"ok": True}
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


@app.delete("/api/memory/preference/{key}")
def api_memory_pref_del(key: str, request: Request):
    _require_auth(request)
    memory.delete_preference(key)
    return {"ok": True}


@app.get("/api/memory/export")
def api_memory_export(request: Request):
    _require_auth(request, check_csrf=False)
    return memory.export_all()


@app.get("/api/notifications")
def api_notifications(request: Request):
    _require_auth(request, check_csrf=False)
    return {"notifications": memory.list_notifications(80)}


@app.post("/api/notifications/read")
def api_notifications_read(request: Request):
    _require_auth(request)
    memory.mark_notifications_read()
    return {"ok": True}


@app.get("/api/logs")
def api_logs(request: Request, limit: int = 200):
    _require_auth(request, check_csrf=False)
    return {"logs": read_recent_logs(min(500, limit))}


@app.get("/api/settings")
def api_get_settings(request: Request):
    _require_auth(request, check_csrf=False)
    cfg = load_config()
    return {
        "config": cfg.model_dump(),
        "openrouter_key_configured": openrouter_engine.has_key(),
    }


@app.post("/api/settings")
def api_save_settings(body: Dict[str, Any], request: Request):
    _require_auth(request)
    current = load_config().model_dump()
    editable = {"ollama_model", "openrouter_model", "offline_only", "whisper_model", "tts_rate", "doctor_mode", "quiet_hours_enabled"}
    if set(body) - editable:
        raise HTTPException(status_code=400, detail="Unsupported settings field.")
    for k, v in body.items():
        current[k] = v
    updated = PatrikConfig(**current)
    save_config(updated)
    log_audit("settings", "updated", "ok")
    return {"ok": True, "config": updated.model_dump()}


@app.get("/api/about")
def api_about(request: Request):
    _require_auth(request, check_csrf=False)
    cfg = load_config()
    return {
        "app": cfg.app_name,
        "version": app.version,
        "python": sys.version,
        "is_admin": is_admin(),
        "db_integrity": memory.integrity_check(),
        "ollama": ollama_engine.health(),
        "openrouter": openrouter_engine.status(),
        "wake_word": wake_word_service.status(),
        "timeout": load_config().listening_timeout_sec,
        "tailscale": auth_manager.tailscale_info(),
        "remote_supported": False,
        "effective_bind_host": "127.0.0.1",
        "system": performance_monitor.snapshot()["system"],
    }


def _shutdown_gracefully() -> None:
    if _uvicorn_server:
        _uvicorn_server.should_exit = True


def main() -> None:
    if not acquire_single_instance_mutex():
        cfg = load_config()
        if "--no-browser" not in sys.argv:
            webbrowser.open(f"http://localhost:{cfg.port}/")
        print("PATRIK AI Ultimate is already running.")
        return

    global _tray, _uvicorn_server
    _tray = PatrikTray(
        on_toggle_voice=lambda: wake_word_service.stop() if wake_word_service.status()["enabled"] else wake_word_service.start(),
        on_emergency_stop=lambda: emergency_stop.trigger("Tray emergency stop", "tray"),
        on_shutdown=_shutdown_gracefully,
    )

    cfg = load_config()
    if cfg.remote_enabled or cfg.bind_host != "127.0.0.1":
        cfg.remote_enabled = False
        cfg.bind_host = "127.0.0.1"
        save_config(cfg)
    host = "127.0.0.1"
    hint = auth_manager.get_initial_password_hint()
    print("=" * 60)
    print("  PATRIK AI v8 | Control Room")
    print(f"  Dashboard: http://localhost:{cfg.port}/")
    if hint:
        print("  Initial password file is in %LOCALAPPDATA%\\PATRIK-AI\\initial_access_password.txt. Change the password after login.")
    print("=" * 60)

    config = uvicorn.Config(app, host=host, port=cfg.port, log_level="info", access_log=False)
    _uvicorn_server = uvicorn.Server(config)

    def _sig_handler(*_args):
        _shutdown_gracefully()

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    # Open browser once server binds (optional unless --no-browser passed)
    if "--no-browser" not in sys.argv:
        threading.Timer(1.5, lambda: webbrowser.open(f"http://localhost:{cfg.port}/")).start()

    _uvicorn_server.run()


if __name__ == "__main__":
    main()
