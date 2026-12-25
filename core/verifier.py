"""Post-Execution Verifier for PATRIK AI Ultimate."""
from __future__ import annotations

from typing import Any, Dict, List


def verify_execution(plan: Dict[str, Any], step_results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Verifies whether planned steps actually succeeded or await user approval."""
    if not plan.get("steps"):
        return {"verified": True, "status": "completed", "pending_approvals": []}

    pending = []
    for r in step_results:
        out = r.get("output") or {}
        if not isinstance(out, dict):
            out = {}
        pending.extend(out.get("approvals") or [])
        if r.get("requires_approval") or out.get("requires_approval"):
            req = r.get("approval_request") or out.get("approval_request")
            if req:
                pending.append(req)
            else:
                return {"verified": False, "status": "failed", "errors": ["Missing approval details"], "pending_approvals": []}
    if len(step_results) != len(plan.get("steps", [])):
        return {"verified": False, "status": "partially_completed", "errors": ["Not all steps executed"], "pending_approvals": pending}
    failures = []
    for r in step_results:
        if r.get("ok") is False:
            failures.append(r.get("error", "Unknown failure"))
        elif isinstance(r.get("output"), dict) and r["output"].get("ok") is False:
            failures.append(r["output"].get("error", "Tool reported failure"))

    if pending and not failures:
        return {"verified": False, "status": "awaiting_approval", "pending_approvals": pending}
    if failures and len(failures) == len(step_results):
        return {"verified": False, "status": "failed", "errors": failures, "pending_approvals": pending}
    if failures:
        return {"verified": False, "status": "partially_completed", "errors": failures, "pending_approvals": pending}
    return {"verified": True, "status": "completed", "pending_approvals": []}
