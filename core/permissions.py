"""4-Level Administrator & Action Permission System for PATRIK AI Ultimate."""
from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from config import load_config, save_config
from core.logger import log_audit
from core.memory import memory
from core.state import emergency_stop, event_bus

LEVEL_NAMES = {
    1: "Level 1 — Read-only",
    2: "Level 2 — Normal operations",
    3: "Level 3 — Preapproved maintenance",
    4: "Level 4 — Administrator operations",
}


class PermissionManager:
    """Enforces 4-level risk gating, approval queue, revocation, and audit history."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: Dict[str, Dict[str, Any]] = {}
        self._approved_callbacks: Dict[str, Callable[[], Any]] = {}

    def requires_approval(self, action_name: str, level: int, risk: str) -> bool:
        cfg = load_config()
        if level <= 1:
            return False
        if level == 2:
            # Level 2 destructive / interrupting actions still ask for confirmation
            return risk in ("high", "confirm")
        if level == 3:
            return action_name not in cfg.preapproved_level3_actions
        return True  # Level 4 ALWAYS requires explicit authorization

    def request_approval(
        self,
        action_name: str,
        level: int,
        risk: str,
        summary: str,
        params: Dict[str, Any],
        executor_fn: Optional[Callable[[], Any]] = None,
    ) -> Dict[str, Any]:
        req_id = str(uuid.uuid4())[:10]
        record = {
            "id": req_id,
            "action": action_name,
            "level": level,
            "level_label": LEVEL_NAMES.get(level, f"Level {level}"),
            "risk": risk,
            "summary": summary,
            "params": params,
            "status": "pending",
            "requested_at": datetime.now(timezone.utc).isoformat(),
        }
        with self._lock:
            self._pending[req_id] = record
            if executor_fn:
                self._approved_callbacks[req_id] = executor_fn

        memory.log_permission(req_id, action_name, level, risk, "pending", {"summary": summary, "params": params})
        log_audit("permissions", f"approval_requested:{action_name}", "pending", {"id": req_id, "level": level, "risk": risk})
        event_bus.emit_sync("permission_request", record)
        return record

    def approve(self, req_id: str, preapprove_level3: bool = False) -> Dict[str, Any]:
        if emergency_stop.is_active():
            return {"ok": False, "error": "Emergency Stop is active. Resume PATRIK before approving operations."}

        with self._lock:
            rec = self._pending.get(req_id)
            cb = self._approved_callbacks.pop(req_id, None)
            if not rec:
                return {"ok": False, "error": f"Approval request {req_id} not found or already resolved."}
            rec["status"] = "approved"
            self._pending.pop(req_id, None)

        if preapprove_level3 and rec["level"] == 3:
            cfg = load_config()
            if rec["action"] not in cfg.preapproved_level3_actions:
                cfg.preapproved_level3_actions.append(rec["action"])
                save_config(cfg)

        memory.log_permission(req_id, rec["action"], rec["level"], rec["risk"], "approved", {"summary": rec["summary"]})
        log_audit("permissions", f"approved:{rec['action']}", "ok", {"id": req_id})

        exec_result = None
        if cb:
            try:
                exec_result = cb()
            except Exception as exc:
                exec_result = {"ok": False, "error": str(exc)}
        return {"ok": True, "request": rec, "execution": exec_result}

    def deny(self, req_id: str, reason: str = "Denied by user") -> Dict[str, Any]:
        with self._lock:
            rec = self._pending.pop(req_id, None)
            self._approved_callbacks.pop(req_id, None)
            if not rec:
                return {"ok": False, "error": f"Approval request {req_id} not found."}
            rec["status"] = "denied"

        memory.log_permission(req_id, rec["action"], rec["level"], rec["risk"], "denied", {"reason": reason})
        log_audit("permissions", f"denied:{rec['action']}", "denied", {"id": req_id, "reason": reason})
        return {"ok": True, "request": rec}

    def revoke_preapproval(self, action_name: str) -> Dict[str, Any]:
        cfg = load_config()
        if action_name in cfg.preapproved_level3_actions:
            cfg.preapproved_level3_actions.remove(action_name)
            save_config(cfg)
            memory.log_permission(str(uuid.uuid4())[:10], action_name, 3, "low", "revoked", {"revoked": True})
            log_audit("permissions", f"revoked:{action_name}", "ok")
        return {"ok": True, "preapproved_level3_actions": cfg.preapproved_level3_actions}

    def list_pending(self) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._pending.values())

    def cancel_all_pending(self) -> int:
        with self._lock:
            count = len(self._pending)
            for req_id, rec in list(self._pending.items()):
                memory.log_permission(req_id, rec["action"], rec["level"], rec["risk"], "cancelled", {"reason": "Emergency stop"})
            self._pending.clear()
            self._approved_callbacks.clear()
        return count


permission_manager = PermissionManager()
emergency_stop.register_callback(lambda _r: permission_manager.cancel_all_pending())
