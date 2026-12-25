"""Automated Acceptance & Integration Test Suite for PATRIK AI Ultimate."""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app as patrik_app
from config import BASE_DIR, is_path_authorized, load_config
from core.brain import brain
from core.memory import MemoryStore
from core.permissions import permission_manager
from core.state import emergency_stop
from engines.ollama_engine import ollama_engine
from engines.vision_engine import vision_engine
from modules.admin_helper import list_allowed_operations, run_elevated_operation
from modules.developer import developer_workspace
from modules.file_manager import file_manager
from modules.performance import performance_monitor
from modules.system_doctor import system_doctor
from modules.voice import voice_engine
from modules.wake_word import wake_word_service
from modules.wifi_sense import wifi_sense
from remote.authentication import auth_manager


@pytest.fixture(autouse=True)
def reset_emergency():
    emergency_stop.resume("test_setup")
    yield
    emergency_stop.resume("test_teardown")


def _auth_client() -> tuple[TestClient, str]:
    client = TestClient(patrik_app.app)
    pw_hint = auth_manager.get_initial_password_hint()
    if pw_hint and ":" in pw_hint:
        pw = pw_hint.splitlines()[0].split(":", 1)[1].strip()
    else:
        auth_manager.set_password("PatrikTest#2026")
        pw = "PatrikTest#2026"
    r = client.post("/api/auth/login", json={"password": pw})
    assert r.status_code == 200, r.text
    csrf = r.json()["csrf"]
    return client, csrf


def test_path_authorization_blocks_jarvis_and_outside():
    cfg = load_config()
    assert is_path_authorized(BASE_DIR / "app.py", cfg.authorized_dirs, cfg.blocked_paths) is True
    assert is_path_authorized(r"C:\Windows\System32\cmd.exe", cfg.authorized_dirs, cfg.blocked_paths) is False
    assert is_path_authorized(Path.home() / "JARVIS-AI" / "secret.py", cfg.authorized_dirs, cfg.blocked_paths) is False


def test_memory_persistence_and_secret_guard(tmp_path: Path):
    db_file = tmp_path / "mem_test.db"
    m1 = MemoryStore(db_path=db_file)
    assert m1.integrity_check()["ok"] is True
    nid = m1.add_note("Test Note", "Check battery health weekly", "system")
    m1.set_preference("tone", "concise")
    with pytest.raises(ValueError):
        m1.set_preference("openrouter_api_key", "sk-should-fail")

    # Re-open DB to verify persistence across restarts
    m2 = MemoryStore(db_path=db_file)
    notes = m2.list_notes()
    assert any(n["id"] == nid for n in notes)
    assert any(p["key"] == "tone" and p["value"] == "concise" for p in m2.get_preferences())
    assert len(m2.search_memory("battery")) >= 1


def test_permission_levels_and_emergency_stop():
    req = permission_manager.request_approval("flush_dns", 3, "low", "Test L3 flush", {})
    assert any(p["id"] == req["id"] for p in permission_manager.list_pending())
    res = permission_manager.deny(req["id"])
    assert res["ok"] is True

    req2 = permission_manager.request_approval("sfc_scan", 4, "medium", "Test L4", {})
    emergency_stop.trigger("Unit test stop", "pytest")
    assert emergency_stop.is_active() is True
    assert permission_manager.list_pending() == []
    blocked = brain.process_instruction("check my laptop performance")
    assert blocked.get("blocked") is True
    emergency_stop.resume("pytest")
    assert emergency_stop.is_active() is False


def test_admin_helper_rejects_arbitrary_operation():
    ops = [o["operation"] for o in list_allowed_operations()]
    assert "sfc_verify" in ops
    res = run_elevated_operation("arbitrary_powershell_exec")
    assert res["ok"] is False
    assert "not permitted" in res["error"]


def test_real_performance_and_network_diagnostics():
    snap = performance_monitor.snapshot()
    assert 0.0 <= snap["cpu"]["usage_pct"] <= 100.0
    assert snap["memory"]["ram_total_gb"] > 1.0
    assert snap["primary_disk"] is not None

    net = wifi_sense.diagnostics()
    assert "gateway_test" in net and "dns_test" in net


def test_system_doctor_diagnostics_and_repair_gating():
    diag = system_doctor.run_diagnostics()
    assert "evidence" in diag and "findings" in diag
    # Level 4 repair must request approval rather than executing silently
    rep = system_doctor.execute_repair("sfc_verify")
    assert rep.get("requires_approval") is True
    permission_manager.deny(rep["approval_request"]["id"])


def test_winrt_ocr_and_screen_snapshot(tmp_path: Path):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (480, 140), "white")
    draw = ImageDraw.Draw(img)
    draw.text((20, 40), "PATRIK AI DIAGNOSTICS 2026", fill="black")
    png = tmp_path / "ocr_test.png"
    img.save(png)
    ocr = vision_engine.extract_text_winrt(png)
    assert ocr["ok"] is True
    assert "PATRIK" in ocr.get("text", "").upper() or len(ocr.get("text", "")) > 0


def test_voice_and_wake_word_honest_status():
    voices = voice_engine.list_tts_voices()
    assert isinstance(voices, list) and len(voices) >= 1
    ww = wake_word_service.status()
    assert "honest_note" in ww
    assert "training_instructions" in ww


def test_file_manager_and_developer_workspace():
    ws_dir = BASE_DIR / "_pytest_tmp_ws"
    if ws_dir.exists():
        shutil.rmtree(ws_dir)
    try:
        res = developer_workspace.create_project(str(BASE_DIR), "_pytest_tmp_ws", "python")
        assert res["ok"] is True
        test_res = developer_workspace.run_tests(str(ws_dir))
        assert test_res["ok"] is True
        assert "1 passed" in test_res["output"]

        browse = file_manager.browse(str(ws_dir))
        assert browse["ok"] is True
        assert any(e["name"] == "main.py" for e in browse["entries"])
    finally:
        shutil.rmtree(ws_dir, ignore_errors=True)


def test_fastapi_endpoints_csrf_and_pairing():
    with TestClient(patrik_app.app) as client:
        assert client.get("/api/healthz").status_code == 200
        # Unauthenticated access blocked
        assert client.get("/api/performance/snapshot").status_code == 401

        client, csrf = _auth_client()
        # Missing CSRF rejected
        assert client.post("/api/memory/note", json={"title": "A", "content": "B"}).status_code == 403
        # With CSRF succeeds
        r_note = client.post("/api/memory/note", headers={"X-CSRF": csrf}, json={"title": "Pytest", "content": "Verified"})
        assert r_note.status_code == 200 and r_note.json()["ok"] is True
        nid = r_note.json()["id"]
        client.delete(f"/api/memory/note/{nid}", headers={"X-CSRF": csrf})

        # Local-only preview deliberately rejects pairing and device token login.
        assert client.post("/api/remote/pairing-code", headers={"X-CSRF": csrf}, json={"device_name": "Pixel Test"}).status_code == 403
        pair_client = TestClient(patrik_app.app)
        assert pair_client.post("/api/auth/pair", json={"pairing_code": "123456", "device_name": "Pixel Test"}).status_code == 403
        assert pair_client.post("/api/auth/login", json={"device_token": "test"}).status_code == 403


def test_ollama_offline_brain_execution():
    h = ollama_engine.health()
    assert h["running"] is True
    assert "llama3.2:3b" in h["models"]

    res = brain.process_instruction("Check my laptop performance")
    assert res["ok"] is True
    assert res["agent"] == "System Doctor"
    assert res["verification"]["verified"] is True


def test_desktop_build_and_health_brief(monkeypatch, tmp_path):
    import remote.authentication as auth_module
    from config import SecretStore
    secrets = {}
    def put(key, value):
        secrets[key] = value
        return True
    monkeypatch.setattr(SecretStore, "get", staticmethod(secrets.get))
    monkeypatch.setattr(SecretStore, "set", staticmethod(put))
    monkeypatch.setattr(auth_module, "INITIAL_CRED_FILE", tmp_path / "initial.txt")
    monkeypatch.setattr(patrik_app, "auth_manager", auth_module.RemoteAuthManager())
    client = TestClient(patrik_app.app)
    assert client.get("/api/healthz").json()["desktop_build"] == "patrik-v8"
    assert client.post("/api/ai/health-brief", json={}).status_code == 401
    client, csrf = _auth_client()
    assert client.post("/api/ai/health-brief", json={}).status_code == 403
    monkeypatch.setattr(performance_monitor, "snapshot", lambda **kwargs: {"memory": {"ram_pct": 96}})
    monkeypatch.setattr(ollama_engine, "chat", lambda *args, **kwargs: {"ok": False})
    r = client.post("/api/ai/health-brief", json={}, headers={"X-CSRF": csrf})
    assert r.status_code == 200
    assert r.json()["readings"]["Memory use (%)"] == 96
    assert r.json()["provider"] == "built_in"


def test_snapshot_when_windows_has_no_network_counter(monkeypatch):
    import modules.performance as performance
    monkeypatch.setattr(performance.psutil, "net_io_counters", lambda: None)
    data = performance_monitor.snapshot(include_battery_health=False)
    assert data["network_io"]["rx_kbps"] == 0
    assert data["network_io"]["bytes_recv_mb"] is None
