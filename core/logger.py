"""Centralized structured logging and audit logging for PATRIK AI Ultimate."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, List

from config import LOGS_DIR

LOG_FILE = LOGS_DIR / "patrik.log"
AUDIT_JSONL = LOGS_DIR / "audit.jsonl"


class JsonLineFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "module": record.name,
            "message": record.getMessage(),
        }
        if hasattr(record, "extra_data") and isinstance(record.extra_data, dict):
            payload["data"] = record.extra_data
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def setup_logging() -> logging.Logger:
    root = logging.getLogger("patrik")
    if root.handlers:
        return root
    root.setLevel(logging.INFO)

    text_handler = RotatingFileHandler(
        LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    text_handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )

    json_handler = RotatingFileHandler(
        AUDIT_JSONL, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    json_handler.setFormatter(JsonLineFormatter())

    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("[%(levelname)s] %(name)s: %(message)s"))

    root.addHandler(text_handler)
    root.addHandler(json_handler)
    root.addHandler(console)
    return root


logger = setup_logging()


def log_audit(category: str, action: str, status: str = "ok", details: Dict[str, Any] | None = None) -> None:
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "category": category,
        "action": action,
        "status": status,
        "details": details or {},
    }
    try:
        with AUDIT_JSONL.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass
    logger.info("[%s] %s (%s)", category, action, status)


def read_recent_logs(limit: int = 200) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    if not AUDIT_JSONL.exists():
        return entries
    try:
        lines = AUDIT_JSONL.read_text(encoding="utf-8", errors="replace").splitlines()
        for line in lines[-limit:]:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except Exception:
                entries.append({"ts": "", "category": "raw", "action": line, "status": "info"})
    except Exception:
        pass
    return list(reversed(entries))
