"""Persistent SQLite Memory & Knowledge Manager for PATRIK AI Ultimate."""
from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from config import DB_PATH


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class MemoryStore:
    """Thread-safe SQLite persistence for conversations, tasks, health, repairs, and preferences."""

    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    provider TEXT DEFAULT '',
                    agent TEXT DEFAULT '',
                    meta_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS preferences (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    source TEXT DEFAULT 'user',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    instruction TEXT NOT NULL,
                    agent TEXT NOT NULL,
                    status TEXT NOT NULL,
                    plan_json TEXT DEFAULT '[]',
                    result_json TEXT DEFAULT '{}',
                    verified INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    completed_at TEXT
                );
                CREATE TABLE IF NOT EXISTS health_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cpu_pct REAL,
                    ram_pct REAL,
                    disk_pct REAL,
                    gpu_pct REAL,
                    gpu_temp REAL,
                    cpu_temp REAL,
                    battery_pct REAL,
                    net_rx_kbps REAL,
                    net_tx_kbps REAL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS repair_reports (
                    id TEXT PRIMARY KEY,
                    problem TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    status TEXT NOT NULL,
                    report_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS scheduled_tasks (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    job_type TEXT NOT NULL,
                    cron_or_interval TEXT NOT NULL,
                    enabled INTEGER DEFAULT 1,
                    params_json TEXT DEFAULT '{}',
                    last_run_at TEXT,
                    last_status TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS schedule_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    output TEXT DEFAULT '',
                    ran_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS permission_logs (
                    id TEXT PRIMARY KEY,
                    action TEXT NOT NULL,
                    level INTEGER NOT NULL,
                    risk TEXT NOT NULL,
                    status TEXT NOT NULL,
                    details_json TEXT DEFAULT '{}',
                    requested_at TEXT NOT NULL,
                    resolved_at TEXT
                );
                CREATE TABLE IF NOT EXISTS registered_devices (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    token_hash TEXT NOT NULL,
                    remote_ip TEXT DEFAULT '',
                    revoked INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    last_seen_at TEXT
                );
                CREATE TABLE IF NOT EXISTS notes (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS notifications (
                    id TEXT PRIMARY KEY,
                    priority TEXT NOT NULL,
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    source TEXT DEFAULT 'system',
                    read INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS security_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    severity TEXT NOT NULL,
                    category TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    details_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS dev_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    workspace TEXT NOT NULL,
                    action TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def integrity_check(self) -> Dict[str, Any]:
        with self._lock, self._connect() as conn:
            res = conn.execute("PRAGMA integrity_check;").fetchone()
            return {"ok": res[0] == "ok", "result": res[0]}

    # --- Conversations ---
    def ensure_conversation(self, conv_id: Optional[str] = None, title: str = "Command Session") -> str:
        cid = conv_id or "default"
        now = _utc_now()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT id FROM conversations WHERE id=?", (cid,)).fetchone()
            if not row:
                conn.execute(
                    "INSERT INTO conversations(id, title, created_at, updated_at) VALUES(?,?,?,?)",
                    (cid, title, now, now),
                )
        return cid

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        provider: str = "",
        agent: str = "",
        meta: Optional[Dict[str, Any]] = None,
    ) -> int:
        self.ensure_conversation(conversation_id)
        now = _utc_now()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO messages(conversation_id, role, content, provider, agent, meta_json, created_at) VALUES(?,?,?,?,?,?,?)",
                (conversation_id, role, content, provider, agent, json.dumps(meta or {}), now),
            )
            conn.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, conversation_id))
            return int(cur.lastrowid)

    def get_messages(self, conversation_id: str = "default", limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT ?",
                (conversation_id, limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def reset_conversation(self, conversation_id: str = "default") -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM messages WHERE conversation_id=?", (conversation_id,))

    # --- Preferences & Feedback ---
    def set_preference(self, key: str, value: str, source: str = "explicit_user") -> None:
        # Guard: never store secrets/keys in plain SQLite preferences
        lowered = key.lower()
        if any(s in lowered for s in ("password", "api_key", "apikey", "secret", "token")):
            raise ValueError("Refusing to store sensitive credentials in SQLite preferences; use SecretStore.")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO preferences(key, value, source, updated_at) VALUES(?,?,?,?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, source=excluded.source, updated_at=excluded.updated_at
                """,
                (key, value, source, _utc_now()),
            )

    def get_preferences(self) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM preferences ORDER BY updated_at DESC").fetchall()]

    def delete_preference(self, key: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM preferences WHERE key=?", (key,))

    # --- Notes ---
    def add_note(self, title: str, content: str, tags: str = "") -> str:
        nid = str(uuid.uuid4())[:8]
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO notes(id, title, content, tags, created_at, updated_at) VALUES(?,?,?,?,?,?)",
                (nid, title, content, tags, now, now),
            )
        return nid

    def update_note(self, note_id: str, title: str, content: str, tags: str = "") -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE notes SET title=?, content=?, tags=?, updated_at=? WHERE id=?",
                (title, content, tags, _utc_now(), note_id),
            )
            return cur.rowcount > 0

    def delete_note(self, note_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM notes WHERE id=?", (note_id,))
            return cur.rowcount > 0

    def list_notes(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM notes ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()]

    # --- Tasks ---
    def save_task(
        self,
        task_id: str,
        instruction: str,
        agent: str,
        status: str,
        plan: List[Dict[str, Any]],
        result: Dict[str, Any],
        verified: bool,
    ) -> None:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tasks(id, instruction, agent, status, plan_json, result_json, verified, created_at, completed_at)
                VALUES(?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                    status=excluded.status, plan_json=excluded.plan_json,
                    result_json=excluded.result_json, verified=excluded.verified,
                    completed_at=excluded.completed_at
                """,
                (
                    task_id,
                    instruction,
                    agent,
                    status,
                    json.dumps(plan),
                    json.dumps(result),
                    1 if verified else 0,
                    now,
                    now if status in ("completed", "failed", "blocked", "cancelled") else None,
                ),
            )

    def list_tasks(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["plan"] = json.loads(d.pop("plan_json") or "[]")
            d["result"] = json.loads(d.pop("result_json") or "{}")
            out.append(d)
        return out

    # --- Health History ---
    def record_health(self, sample: Dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO health_history(cpu_pct, ram_pct, disk_pct, gpu_pct, gpu_temp, cpu_temp, battery_pct, net_rx_kbps, net_tx_kbps, created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    sample.get("cpu_pct"),
                    sample.get("ram_pct"),
                    sample.get("disk_pct"),
                    sample.get("gpu_pct"),
                    sample.get("gpu_temp"),
                    sample.get("cpu_temp"),
                    sample.get("battery_pct"),
                    sample.get("net_rx_kbps"),
                    sample.get("net_tx_kbps"),
                    _utc_now(),
                ),
            )

    def get_health_history(self, limit: int = 120) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM health_history ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in reversed(rows)]

    # --- Repair Reports ---
    def save_repair_report(self, report: Dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO repair_reports(id, problem, severity, status, report_json, created_at)
                VALUES(?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET status=excluded.status, report_json=excluded.report_json
                """,
                (
                    report["id"],
                    report["problem_detected"],
                    report["severity"],
                    report["status"],
                    json.dumps(report),
                    report["detection_time"],
                ),
            )

    def list_repair_reports(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT report_json FROM repair_reports ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [json.loads(r["report_json"]) for r in rows]

    # --- Permission Logs ---
    def log_permission(self, perm_id: str, action: str, level: int, risk: str, status: str, details: Dict[str, Any]) -> None:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO permission_logs(id, action, level, risk, status, details_json, requested_at, resolved_at)
                VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET status=excluded.status, details_json=excluded.details_json, resolved_at=excluded.resolved_at
                """,
                (
                    perm_id,
                    action,
                    level,
                    risk,
                    status,
                    json.dumps(details),
                    now,
                    now if status != "pending" else None,
                ),
            )

    def list_permission_logs(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM permission_logs ORDER BY requested_at DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["details"] = json.loads(d.pop("details_json") or "{}")
            out.append(d)
        return out

    # --- Devices ---
    def register_device(self, device_id: str, name: str, token_hash: str, remote_ip: str = "") -> None:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO registered_devices(id, name, token_hash, remote_ip, revoked, created_at, last_seen_at) VALUES(?,?,?,?,0,?,?)",
                (device_id, name, token_hash, remote_ip, now, now),
            )

    def get_device_by_token_hash(self, token_hash: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM registered_devices WHERE token_hash=? AND revoked=0", (token_hash,)).fetchone()
            return dict(row) if row else None

    def touch_device(self, device_id: str, remote_ip: str = "") -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE registered_devices SET last_seen_at=?, remote_ip=? WHERE id=?", (_utc_now(), remote_ip, device_id))

    def list_devices(self) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT id, name, remote_ip, revoked, created_at, last_seen_at FROM registered_devices ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def revoke_device(self, device_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("UPDATE registered_devices SET revoked=1 WHERE id=?", (device_id,))
            return cur.rowcount > 0

    # --- Notifications ---
    def add_notification(self, priority: str, title: str, message: str, source: str = "system") -> Dict[str, Any]:
        nid = str(uuid.uuid4())[:10]
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO notifications(id, priority, title, message, source, read, created_at) VALUES(?,?,?,?,?,0,?)",
                (nid, priority, title, message, source, now),
            )
        return {"id": nid, "priority": priority, "title": title, "message": message, "source": source, "read": 0, "created_at": now}

    def list_notifications(self, limit: int = 80) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM notifications ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()]

    def mark_notifications_read(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE notifications SET read=1")

    # --- Security & Dev History ---
    def add_security_event(self, severity: str, category: str, summary: str, details: Optional[Dict[str, Any]] = None) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO security_events(severity, category, summary, details_json, created_at) VALUES(?,?,?,?,?)",
                (severity, category, summary, json.dumps(details or {}), _utc_now()),
            )

    def list_security_events(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM security_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["details"] = json.loads(d.pop("details_json") or "{}")
            out.append(d)
        return out

    def add_dev_history(self, workspace: str, action: str, summary: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO dev_history(workspace, action, summary, created_at) VALUES(?,?,?,?)",
                (workspace, action, summary, _utc_now()),
            )

    def list_dev_history(self, limit: int = 60) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM dev_history ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]

    # --- Schedules ---
    def upsert_schedule(self, task_id: str, name: str, job_type: str, spec: str, enabled: bool, params: Dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO scheduled_tasks(id, name, job_type, cron_or_interval, enabled, params_json, created_at)
                VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET name=excluded.name, job_type=excluded.job_type,
                    cron_or_interval=excluded.cron_or_interval, enabled=excluded.enabled, params_json=excluded.params_json
                """,
                (task_id, name, job_type, spec, 1 if enabled else 0, json.dumps(params), _utc_now()),
            )

    def list_schedules(self) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM scheduled_tasks ORDER BY created_at DESC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["params"] = json.loads(d.pop("params_json") or "{}")
            out.append(d)
        return out

    def delete_schedule(self, task_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM scheduled_tasks WHERE id=?", (task_id,))

    def record_schedule_run(self, task_id: str, status: str, output: str) -> None:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute("INSERT INTO schedule_runs(task_id, status, output, ran_at) VALUES(?,?,?,?)", (task_id, status, output[:4000], now))
            conn.execute("UPDATE scheduled_tasks SET last_run_at=?, last_status=? WHERE id=?", (now, status, task_id))

    def list_schedule_runs(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM schedule_runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]

    # --- Search, Retention, Export ---
    @staticmethod
    def _tokens(text: str) -> Counter:
        return Counter(re.findall(r"[a-zA-Z0-9_\u0D00-\u0D7F]+", text.lower()))

    @classmethod
    def _cosine(cls, a: Counter, b: Counter) -> float:
        if not a or not b:
            return 0.0
        common = set(a.keys()) & set(b.keys())
        num = sum(a[k] * b[k] for k in common)
        den = math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values()))
        return num / den if den else 0.0

    def search_memory(self, query: str, limit: int = 20) -> List[Dict[str, Any]]:
        q_tok = self._tokens(query)
        q_like = f"%{query}%"
        results: List[Dict[str, Any]] = []
        with self._lock, self._connect() as conn:
            for r in conn.execute("SELECT id, title, content, updated_at FROM notes ORDER BY updated_at DESC LIMIT 200"):
                score = self._cosine(q_tok, self._tokens(f"{r['title']} {r['content']}"))
                if query.lower() in (r["title"] + " " + r["content"]).lower() or score > 0.12:
                    results.append({"type": "note", "id": r["id"], "title": r["title"], "snippet": r["content"][:200], "score": round(score, 3), "ts": r["updated_at"]})
            for r in conn.execute("SELECT key, value, updated_at FROM preferences"):
                score = self._cosine(q_tok, self._tokens(f"{r['key']} {r['value']}"))
                if query.lower() in (r["key"] + " " + r["value"]).lower() or score > 0.12:
                    results.append({"type": "preference", "id": r["key"], "title": r["key"], "snippet": r["value"], "score": round(score, 3), "ts": r["updated_at"]})
            for r in conn.execute("SELECT id, role, content, created_at FROM messages WHERE content LIKE ? ORDER BY id DESC LIMIT 40", (q_like,)):
                results.append({"type": "message", "id": str(r["id"]), "title": f"Chat ({r['role']})", "snippet": r["content"][:200], "score": 0.5, "ts": r["created_at"]})
            for r in conn.execute("SELECT id, instruction, status, created_at FROM tasks WHERE instruction LIKE ? ORDER BY created_at DESC LIMIT 30", (q_like,)):
                results.append({"type": "task", "id": r["id"], "title": r["status"], "snippet": r["instruction"][:200], "score": 0.5, "ts": r["created_at"]})
        results.sort(key=lambda x: x["score"], reverse=True)
        return results[:limit]

    def prune_old_records(self, retention_days: int) -> Dict[str, int]:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max(1, retention_days))).isoformat()
        with self._lock, self._connect() as conn:
            h = conn.execute("DELETE FROM health_history WHERE created_at < ?", (cutoff,)).rowcount
            m = conn.execute("DELETE FROM messages WHERE created_at < ?", (cutoff,)).rowcount
            n = conn.execute("DELETE FROM notifications WHERE created_at < ? AND read=1", (cutoff,)).rowcount
        return {"health_deleted": h, "messages_deleted": m, "notifications_deleted": n}

    def export_all(self) -> Dict[str, Any]:
        return {
            "exported_at": _utc_now(),
            "preferences": self.get_preferences(),
            "notes": self.list_notes(500),
            "tasks": self.list_tasks(200),
            "repair_reports": self.list_repair_reports(100),
            "schedules": self.list_schedules(),
            "permission_logs": self.list_permission_logs(200),
        }


memory = MemoryStore()
