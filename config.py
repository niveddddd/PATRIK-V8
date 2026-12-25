"""Central configuration and secure credential access for PATRIK AI Ultimate."""
from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from typing import List, Optional

import keyring
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "PATRIK-AI"
LOGS_DIR = DATA_DIR / "logs"
DB_PATH = DATA_DIR / "patrik_memory.db"
CONFIG_PATH = DATA_DIR / "config.json"
BACKUPS_DIR = DATA_DIR / "backups"
ADMIN_IPC_DIR = DATA_DIR / "admin_ipc"
ASSETS_DIR = BASE_DIR / "assets"
FRONTEND_DIR = BASE_DIR / "frontend"

KEYRING_SERVICE = "PATRIK-AI-Ultimate"
USER_HOME = Path.home()

for _d in (DATA_DIR, LOGS_DIR, BACKUPS_DIR, ADMIN_IPC_DIR, ASSETS_DIR, FRONTEND_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def _default_authorized_dirs() -> List[str]:
    candidates = [
        str(BASE_DIR),
        str(USER_HOME / "Documents"),
        str(USER_HOME / "Downloads"),
        str(USER_HOME / "Pictures"),
    ]
    return [c for c in candidates if Path(c).exists()] or [str(BASE_DIR)]


def _default_dev_workspaces() -> List[str]:
    ws = [str(BASE_DIR)]
    projects = USER_HOME / "Projects"
    if projects.exists():
        ws.append(str(projects))
    return ws


class PatrikConfig(BaseModel):
    app_name: str = "PATRIK AI Ultimate"
    version: str = "2.0.0"

    # Server & Remote
    bind_host: str = "127.0.0.1"
    port: int = 8766
    remote_enabled: bool = False
    tailscale_bind_enabled: bool = True
    session_ttl_minutes: int = 720

    # AI Engines
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "llama3.2:3b"
    ollama_fallback_model: str = "llama3.2:3b"
    openrouter_model: str = "meta-llama/llama-3.3-70b-instruct:free"
    offline_only: bool = False
    ai_provider_preference: str = "auto"  # auto | ollama | openrouter
    ai_language: str = "en"  # en (default) | ml
    vision_engine: str = "winrt_ocr"  # winrt_ocr | openrouter_vision | ollama_vision
    vision_model: str = ""

    # Voice & Wake Word
    wake_word_enabled: bool = False
    wake_word_engine: str = "whisper_keyword"  # onnx | whisper_keyword
    wake_word_sensitivity: float = 0.55
    listening_timeout_sec: float = 8.0
    mic_device_index: Optional[int] = None
    mic_muted: bool = False
    whisper_model: str = "tiny"
    voice_language: str = "en"  # en (default) | ml | auto
    tts_voice: str = ""
    tts_rate: int = 180
    spoken_alerts: bool = False
    save_voice_recordings: bool = False

    # System Doctor & Monitoring
    doctor_mode: str = "monitoring_only"  # monitoring_only | smart_maintenance | manual_repair | admin_repair | scheduled
    health_poll_sec: int = 10
    cpu_alert_threshold: float = 92.0
    ram_alert_threshold: float = 90.0
    temp_alert_threshold: float = 88.0
    disk_low_gb_threshold: float = 15.0
    battery_low_threshold: int = 20

    # Notifications & Quiet Hours
    desktop_notifications: bool = True
    quiet_hours_enabled: bool = False
    quiet_hours_start: str = "23:00"
    quiet_hours_end: str = "07:00"

    # Live Screen
    screen_sharing_approved: bool = False
    stream_fps: int = 3
    stream_quality: int = 65

    # Authorized Paths & Security
    authorized_dirs: List[str] = Field(default_factory=_default_authorized_dirs)
    dev_workspaces: List[str] = Field(default_factory=_default_dev_workspaces)
    blocked_paths: List[str] = Field(default_factory=lambda: [
        str(USER_HOME / "JARVIS-AI"),
        str(USER_HOME / "OneDrive" / "Desktop" / "JARVIS-AI"),
    ])
    preapproved_level3_actions: List[str] = Field(default_factory=list)
    memory_retention_days: int = 90

    # UI
    theme: str = "cyber-dark"
    accent: str = "cyan"


class SecretStore:
    """Windows Credential Manager backed secret store with safe runtime caching."""

    @staticmethod
    def get(name: str) -> Optional[str]:
        try:
            val = keyring.get_password(KEYRING_SERVICE, name)
            return val
        except Exception:
            return None

    @staticmethod
    def set(name: str, value: str) -> bool:
        try:
            keyring.set_password(KEYRING_SERVICE, name, value)
            return True
        except Exception:
            return False

    @staticmethod
    def delete(name: str) -> bool:
        try:
            keyring.delete_password(KEYRING_SERVICE, name)
            return True
        except Exception:
            return False

    @classmethod
    def ensure_session_secret(cls) -> str:
        existing = cls.get("session_hmac_secret")
        if existing and len(existing) >= 32:
            return existing
        secret = secrets.token_hex(32)
        cls.set("session_hmac_secret", secret)
        return secret

    @classmethod
    def has_admin_password(cls) -> bool:
        return bool(cls.get("admin_password_hash"))


def load_config() -> PatrikConfig:
    if CONFIG_PATH.exists():
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            return PatrikConfig(**raw)
        except Exception:
            pass
    cfg = PatrikConfig()
    save_config(cfg)
    return cfg


def save_config(cfg: PatrikConfig) -> PatrikConfig:
    CONFIG_PATH.write_text(cfg.model_dump_json(indent=2), encoding="utf-8")
    return cfg


def is_path_authorized(target: str | Path, roots: List[str], blocked: List[str] | None = None) -> bool:
    """Verify target path resolves strictly within one of the authorized roots and not in blocked paths."""
    try:
        resolved = Path(target).expanduser().resolve()
    except Exception:
        return False

    for b in (blocked or []):
        try:
            b_res = Path(b).expanduser().resolve()
            if resolved == b_res or b_res in resolved.parents:
                return False
        except Exception:
            continue

    for r in roots:
        try:
            r_res = Path(r).expanduser().resolve()
            if resolved == r_res or r_res in resolved.parents:
                return True
        except Exception:
            continue
    return False
