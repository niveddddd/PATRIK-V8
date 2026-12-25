"""Remote Authentication, Device Pairing, Rate Limiting, CSRF, and Tailscale Inspection."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets
import shutil
import subprocess
import threading
import time
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import psutil

from config import DATA_DIR, SecretStore, load_config
from core.logger import log_audit
from core.memory import memory

INITIAL_CRED_FILE = DATA_DIR / "initial_access_password.txt"


def _hash_password(password: str, salt_hex: Optional[str] = None) -> str:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 210_000)
    return f"{salt.hex()}:{dk.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, dk_hex = stored.split(":", 1)
        candidate = _hash_password(password, salt_hex)
        return hmac.compare_digest(candidate, stored)
    except Exception:
        return False


class RemoteAuthManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: Dict[str, Dict[str, Any]] = {}
        self._pairing_codes: Dict[str, Dict[str, Any]] = {}
        self._failed_attempts: Dict[str, List[float]] = defaultdict(list)
        self._secret = SecretStore.ensure_session_secret()
        self._ensure_password_initialized()

    def _ensure_password_initialized(self) -> None:
        if not SecretStore.get("admin_password_hash"):
            initial_pw = secrets.token_urlsafe(12)
            if not SecretStore.set("admin_password_hash", _hash_password(initial_pw)):
                log_audit("auth", "credential_store_unavailable", "failed")
                return
            try:
                INITIAL_CRED_FILE.write_text(
                    f"PATRIK AI Initial Access Password: {initial_pw}\n"
                    "Change this password inside Dashboard -> Remote Control or Settings.\n",
                    encoding="utf-8",
                )
            except Exception:
                pass

    def get_initial_password_hint(self) -> Optional[str]:
        if INITIAL_CRED_FILE.exists():
            try:
                return INITIAL_CRED_FILE.read_text(encoding="utf-8").strip()
            except Exception:
                return None
        return None

    def set_password(self, new_password: str) -> Dict[str, Any]:
        if len(new_password.strip()) < 8:
            return {"ok": False, "error": "Password must be at least 8 characters."}
        if not SecretStore.set("admin_password_hash", _hash_password(new_password.strip())):
            return {"ok": False, "error": "Windows Credential Manager could not save the new password. Your current sign-in was not changed."}
        try:
            INITIAL_CRED_FILE.unlink(missing_ok=True)
        except Exception:
            pass
        with self._lock:
            self._sessions.clear()
            self._pairing_codes.clear()
        log_audit("auth", "password_changed", "ok")
        return {"ok": True}

    def _is_rate_limited(self, client_ip: str) -> bool:
        now = time.monotonic()
        with self._lock:
            attempts = [t for t in self._failed_attempts[client_ip] if now - t < 300]
            self._failed_attempts[client_ip] = attempts
            return len(attempts) >= 6

    def _record_failure(self, client_ip: str) -> None:
        with self._lock:
            self._failed_attempts[client_ip].append(time.monotonic())
        memory.add_security_event("warning", "auth_failure", f"Failed authentication attempt from {client_ip}")
        log_audit("auth", "login_failed", "denied", {"ip": client_ip})

    def login_with_password(self, password: str, client_ip: str = "127.0.0.1", user_agent: str = "") -> Dict[str, Any]:
        if self._is_rate_limited(client_ip):
            return {"ok": False, "rate_limited": True, "error": "Too many failed attempts. Wait 5 minutes."}

        stored = SecretStore.get("admin_password_hash") or ""
        if not stored:
            return {"ok": False, "setup_unavailable": True, "error": "PATRIK could not read its password from Windows Credential Manager. Start PATRIK under your normal Windows account and check the startup log."}
        if not _verify_password(password, stored):
            self._record_failure(client_ip)
            return {"ok": False, "error": "Invalid password."}

        return self._create_session(client_ip, user_agent, auth_type="password")

    def create_pairing_code(self, device_name: str = "Android Phone") -> Dict[str, Any]:
        code = f"{secrets.randbelow(900000) + 100000}"
        exp = time.monotonic() + 300
        with self._lock:
            self._pairing_codes[code] = {"device_name": device_name[:60], "expires_at": exp}
        log_audit("auth", "pairing_code_created", "ok", {"device_name": device_name})
        return {
            "ok": True,
            "pairing_code": code,
            "expires_in_sec": 300,
            "device_name": device_name,
        }

    def pair_device(self, pairing_code: str, device_name: str = "", client_ip: str = "") -> Dict[str, Any]:
        if self._is_rate_limited(client_ip):
            return {"ok": False, "rate_limited": True, "error": "Rate limit exceeded."}

        with self._lock:
            entry = self._pairing_codes.get(pairing_code.strip())
            if not entry or time.monotonic() > entry["expires_at"]:
                self._pairing_codes.pop(pairing_code.strip(), None)
                self._record_failure(client_ip)
                return {"ok": False, "error": "Invalid or expired pairing code."}
            self._pairing_codes.pop(pairing_code.strip(), None)
            final_name = (device_name or entry["device_name"] or "Mobile Device")[:60]

        raw_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        dev_id = str(uuid.uuid4())[:10]
        memory.register_device(dev_id, final_name, token_hash, client_ip)
        sess = self._create_session(client_ip, final_name, auth_type="paired_device", device_id=dev_id)
        log_audit("auth", "device_paired", "ok", {"device_id": dev_id, "name": final_name, "ip": client_ip})
        return {**sess, "device_id": dev_id, "device_name": final_name, "device_token": raw_token}

    def login_with_device_token(self, raw_token: str, client_ip: str = "") -> Dict[str, Any]:
        if self._is_rate_limited(client_ip):
            return {"ok": False, "rate_limited": True, "error": "Rate limit exceeded."}
        token_hash = hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()
        dev = memory.get_device_by_token_hash(token_hash)
        if not dev:
            self._record_failure(client_ip)
            return {"ok": False, "error": "Invalid or revoked device token."}
        memory.touch_device(dev["id"], client_ip)
        return self._create_session(client_ip, dev["name"], auth_type="device_token", device_id=dev["id"])

    def _create_session(self, client_ip: str, label: str, auth_type: str, device_id: str = "") -> Dict[str, Any]:
        cfg = load_config()
        sid = secrets.token_urlsafe(24)
        csrf = secrets.token_hex(20)
        ws_token = secrets.token_urlsafe(20)
        expires = datetime.now(timezone.utc) + timedelta(minutes=max(15, cfg.session_ttl_minutes))
        session_obj = {
            "sid": sid,
            "csrf": csrf,
            "ws_token": ws_token,
            "ip": client_ip,
            "label": label,
            "auth_type": auth_type,
            "device_id": device_id,
            "is_remote": client_ip not in ("127.0.0.1", "::1", "localhost", "testclient"),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "expires_at": expires.isoformat(),
            "expires_ts": expires.timestamp(),
        }
        with self._lock:
            self._sessions[sid] = session_obj
        log_audit("auth", "session_created", "ok", {"ip": client_ip, "remote": session_obj["is_remote"], "type": auth_type})
        return {"ok": True, "session": session_obj}

    def validate_session(self, sid: Optional[str]) -> Optional[Dict[str, Any]]:
        if not sid:
            return None
        with self._lock:
            s = self._sessions.get(sid)
            if not s:
                return None
            if time.time() > s["expires_ts"]:
                self._sessions.pop(sid, None)
                return None
            if s.get("device_id"):
                # Verify device wasn't revoked
                devs = {d["id"]: d for d in memory.list_devices()}
                d = devs.get(s["device_id"])
                if not d or d.get("revoked"):
                    self._sessions.pop(sid, None)
                    return None
            return s

    def validate_ws_token(self, token: Optional[str]) -> Optional[Dict[str, Any]]:
        if not token:
            return None
        with self._lock:
            for s in list(self._sessions.values()):
                if hmac.compare_digest(s["ws_token"], token) and time.time() <= s["expires_ts"]:
                    return s
        return None

    def revoke_session(self, sid: str) -> None:
        with self._lock:
            self._sessions.pop(sid, None)

    def active_sessions(self) -> List[Dict[str, Any]]:
        now = time.time()
        with self._lock:
            active = []
            for sid, s in list(self._sessions.items()):
                if now > s["expires_ts"]:
                    self._sessions.pop(sid, None)
                    continue
                active.append({
                    "sid_prefix": sid[:8],
                    "ip": s["ip"],
                    "label": s["label"],
                    "is_remote": s["is_remote"],
                    "auth_type": s["auth_type"],
                    "created_at": s["created_at"],
                    "expires_at": s["expires_at"],
                })
            return active

    @staticmethod
    def tailscale_info() -> Dict[str, Any]:
        """Inspects local Tailscale interface & CLI without exposing to public internet."""
        tailscale_ips: List[str] = []
        cgnat = ipaddress.ip_network("100.64.0.0/10")
        for iface, addrs in psutil.net_if_addrs().items():
            for addr in addrs:
                if addr.family == 2:  # AF_INET
                    try:
                        ip = ipaddress.ip_address(addr.address)
                        if ip in cgnat or "tailscale" in iface.lower():
                            tailscale_ips.append(addr.address)
                    except Exception:
                        pass

        cli_path = shutil.which("tailscale") or (
            r"C:\Program Files\Tailscale\tailscale.exe"
            if shutil.os.path.exists(r"C:\Program Files\Tailscale\tailscale.exe")
            else None
        )
        cli_status = ""
        if cli_path:
            try:
                proc = subprocess.run([cli_path, "status"], capture_output=True, text=True, timeout=4)
                cli_status = (proc.stdout or proc.stderr).strip()[:1500]
            except Exception as exc:
                cli_status = str(exc)

        cfg = load_config()
        return {
            "tailscale_installed": bool(cli_path or tailscale_ips),
            "tailscale_ips": tailscale_ips,
            "cli_status": cli_status or ("Not installed on this machine" if not tailscale_ips else "Active interface detected"),
            "remote_enabled": cfg.remote_enabled,
            "bind_host": cfg.bind_host,
            "port": cfg.port,
            "recommended_mobile_url": f"http://{tailscale_ips[0]}:{cfg.port}" if (tailscale_ips and cfg.remote_enabled) else None,
            "requirement_note": "Your laptop must stay powered on and connected to the internet/Tailscale for remote mobile access.",
        }


auth_manager = RemoteAuthManager()
