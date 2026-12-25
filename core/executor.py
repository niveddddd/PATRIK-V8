"""Authorized Tool Executor with Strict Schema Validation, Centralized Permission Gating & Retries."""
from __future__ import annotations

from typing import Any, Dict, List

from pydantic import ValidationError

from core.logger import log_audit
from core.permissions import permission_manager
from core.state import emergency_stop
from core.tools import TOOL_REGISTRY

# Tools that already create specialized PermissionManager requests internally
SELF_GATED_TOOLS = {"run_repair_workflow", "flush_dns_cache", "power_action"}


class TaskExecutor:
    MAX_RETRIES = 0

    def execute_steps(self, steps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        for idx, step in enumerate(steps):
            tname = step.get("tool", "")
            raw_args = step.get("args") or {}

            if emergency_stop.is_active() and tname != "trigger_emergency_stop":
                results.append({"step": idx + 1, "tool": tname, "ok": False, "error": "Halted by Emergency Stop."})
                break

            spec = TOOL_REGISTRY.get(tname)
            if not spec:
                results.append({"step": idx + 1, "tool": tname, "ok": False, "error": f"Unknown tool '{tname}'."})
                continue

            try:
                validated = spec.schema(**raw_args)
            except ValidationError as exc:
                results.append({"step": idx + 1, "tool": tname, "ok": False, "error": "The requested action has invalid or unsupported parameters."})
                continue

            # Centralized permission & risk evaluation for all Level >= 2 confirm / Level 3 / Level 4 tools
            if tname not in SELF_GATED_TOOLS and permission_manager.requires_approval(tname, spec.level, spec.risk):
                req = permission_manager.request_approval(
                    action_name=tname,
                    level=spec.level,
                    risk=spec.risk,
                    summary=f"Authorize '{tname}' ({spec.agent}) with params {validated.model_dump()}",
                    params=validated.model_dump(),
                    executor_fn=lambda s=spec, v=validated: s.fn(v),
                )
                results.append({
                    "step": idx + 1,
                    "tool": tname,
                    "agent": spec.agent,
                    "ok": True,
                    "requires_approval": True,
                    "approval_request": req,
                })
                continue

            attempt = 0
            out: Dict[str, Any] = {}
            while attempt <= self.MAX_RETRIES:
                attempt += 1
                try:
                    out = spec.fn(validated)
                    if isinstance(out, dict) and out.get("ok", True) is False and not out.get("requires_approval"):
                        err_low = str(out.get("error", "")).lower()
                        if attempt <= self.MAX_RETRIES and not any(k in err_low for k in ("not found", "unknown", "outside", "refusing")):
                            continue
                    break
                except PermissionError as exc:
                    out = {"ok": False, "error": "Operation failed. Check the relevant dashboard or Windows permissions."}
                    break
                except Exception as exc:
                    out = {"ok": False, "error": "Operation failed. Check the relevant dashboard or Windows permissions."}
                    if attempt <= self.MAX_RETRIES:
                        continue

            log_audit("executor", f"tool:{tname}", "ok" if out.get("ok", True) else "failed", {"attempt": attempt})
            results.append({"step": idx + 1, "tool": tname, "agent": spec.agent, "output": out})

        return results


task_executor = TaskExecutor()
