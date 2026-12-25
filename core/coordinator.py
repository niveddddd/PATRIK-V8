"""Multi-Agent Coordinator, Deterministic English Report Synthesizer & Hybrid AI Brain."""
from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List, Optional

from config import load_config
from core.executor import task_executor
from core.logger import log_audit
from core.memory import memory
from core.planner import PATRIK_STYLE, build_planner_prompt, fast_intent_plan, validate_plan
from core.state import emergency_stop
from core.verifier import verify_execution
from engines.ollama_engine import contains_malayalam, is_corrupted_or_repetitive, ollama_engine
from engines.openrouter_engine import openrouter_engine

SPECIALIZED_AGENTS = [
    {"name": "Main Coordinator", "role": "Understands instructions, selects agents, maintains context, and coordinates multi-step workflows."},
    {"name": "Windows Operator", "role": "Controls authorized Windows applications, windows, audio, display, clipboard, and power."},
    {"name": "System Doctor", "role": "Monitors hardware health, performs root-cause diagnostics, and runs verified repairs."},
    {"name": "Security Agent", "role": "Monitors Defender, Firewall, USB devices, connections, and audit trails."},
    {"name": "Network Agent", "role": "Diagnoses Wi-Fi, DNS, gateway latency, and internet connectivity."},
    {"name": "Developer Agent", "role": "Creates, analyzes, tests, and manages projects in authorized workspaces."},
    {"name": "Productivity Agent", "role": "Manages reminders, schedules, files, and routine tasks."},
    {"name": "Research Agent", "role": "Collects and summarizes information from authorized web sources."},
    {"name": "Memory Agent", "role": "Manages personal preferences, language settings, notes, and task history."},
]


def _format_deterministic_report(plan: Dict[str, Any], step_results: List[Dict[str, Any]], verification: Dict[str, Any]) -> str:
    """Produces an accurate, readable plain-English report directly from real observed tool outputs."""
    lines: List[str] = []

    for r in step_results:
        t = r.get("tool", "")
        if r.get("requires_approval"):
            req = r["approval_request"]
            lines.append(
                f"Authorization required for '{req['action']}' ({req['level_label']}, risk: {req['risk']}).\n"
                f"Why: {req['summary']}\n"
                "Please approve or deny it in the Administrator Permissions tab."
            )
            continue

        out = r.get("output") or {}
        if isinstance(out, dict) and out.get("requires_approval"):
            req = out["approval_request"]
            lines.append(
                f"Authorization required for '{req['action']}' ({req['level_label']}, risk: {req['risk']}).\n"
                f"Action: {req['summary']}\n"
                "Please approve or deny it in Administrator Permissions before PATRIK executes it."
            )
            continue

        if r.get("ok") is False or (isinstance(out, dict) and out.get("ok") is False):
            lines.append(f"Action '{t}' failed: {r.get('error') or out.get('error', 'Unknown error')}.")
            continue

        if t == "engineer_plus":
            lines.append("Maintenance results (read-only): " + json.dumps(out, ensure_ascii=False, default=str))
        elif t == "autonomous_investigation":
            from modules.autonomous_engineer import format_report
            lines.append(format_report(out))
        elif t in ("windows_update_errors", "driver_problems", "network_processes"):
            items = out.get("items", [])
            lines.append(out.get("note", "Read-only diagnostic results:") + "\n" + ("\n".join(json.dumps(item, ensure_ascii=False, default=str) for item in items) if items else "No matching records returned. This does not establish that all components are healthy."))
        elif t == "set_language_preference":
            lines.append(out.get("message", "Language preference updated."))

        elif t in ("investigate_system_health", "run_windows_diagnostics"):
            ev = out.get("evidence") or {}
            perf = ev.get("performance") or {}
            cpu = perf.get("cpu") or {}
            mem = perf.get("memory") or {}
            gpu = perf.get("gpu") or {}
            disk = perf.get("primary_disk") or {}
            bat = perf.get("battery") or {}
            bat_h = bat.get("health") or {}
            net = ev.get("network") or {}
            findings = out.get("findings") or []

            lines.append("What was checked: CPU, NVIDIA GPU, RAM & top processes, disk space & I/O, battery health, Wi-Fi/DNS, and Windows Event Logs/services/drivers.")
            lines.append(
                f"Current readings: CPU {cpu.get('usage_pct')}% ({cpu.get('freq_mhz')} MHz), "
                f"RAM {mem.get('ram_pct')}% ({mem.get('ram_used_gb')}/{mem.get('ram_total_gb')} GB used, {mem.get('ram_available_gb')} GB free), "
                f"Disk {disk.get('free_gb')} GB free of {disk.get('total_gb')} GB ({disk.get('used_pct')}% used)."
            )
            if gpu.get("available"):
                lines.append(f"GPU: {gpu.get('name')} at {gpu.get('usage_pct')}% load, {gpu.get('temp_c')}°C, {gpu.get('memory_used_mb')}/{gpu.get('memory_total_mb')} MB VRAM.")
            if bat_h.get("available"):
                lines.append(f"Battery: {bat.get('percent')}% charge ({'Plugged in' if bat.get('plugged_in') else 'On battery'}), health {bat_h.get('health_pct')}% ({bat_h.get('wear_pct')}% wear, {bat_h.get('cycle_count')} cycles).")
            lines.append(f"Network: {net.get('status')} (Wi-Fi: {net.get('wifi', {}).get('ssid') or 'N/A'}, Signal: {net.get('wifi', {}).get('signal_pct')}% , Internet: {'OK' if net.get('internet_ok') else 'Offline'}, DNS: {'OK' if net.get('dns_ok') else 'Failed'}).")

            if findings:
                lines.append(f"\nIssues & observations found ({len(findings)}):")
                for idx_f, f in enumerate(findings, 1):
                    perm_note = " (Requires your approval)" if f.get("permission_required") else " (Read-only info)"
                    lines.append(
                        f"{idx_f}. [{f.get('severity', 'info').upper()}] {f.get('problem')}\n"
                        f"   Why: {f.get('probable_cause')}\n"
                        f"   Recommendation: {f.get('recommendation')}{perm_note}"
                    )
            else:
                lines.append("\nResult: No system errors or hardware bottlenecks were found. Your laptop looks healthy.")

        elif t == "get_system_performance":
            cpu = out.get("cpu") or {}
            mem = out.get("memory") or {}
            gpu = out.get("gpu") or {}
            disk = out.get("primary_disk") or {}
            dio = out.get("disk_io") or {}
            bat = out.get("battery") or {}
            procs = out.get("top_ram_processes") or []

            lines.append(
                f"Performance snapshot:\n"
                f"- CPU: {cpu.get('usage_pct')}% at {cpu.get('freq_mhz')} MHz ({cpu.get('temp_c') or 'Temp N/A'})\n"
                f"- RAM: {mem.get('ram_pct')}% used ({mem.get('ram_used_gb')} GB / {mem.get('ram_total_gb')} GB; {mem.get('ram_available_gb')} GB available)\n"
                f"- Disk (C:): {disk.get('free_gb')} GB free of {disk.get('total_gb')} GB ({disk.get('used_pct')}% used) | Activity: Read {dio.get('read_mb_s', 0)} MB/s, Write {dio.get('write_mb_s', 0)} MB/s"
            )
            if gpu.get("available"):
                lines.append(f"- GPU ({gpu.get('name')}): {gpu.get('usage_pct')}% usage, {gpu.get('temp_c')}°C, {gpu.get('memory_used_mb')}/{gpu.get('memory_total_mb')} MB VRAM")
            if bat.get("present"):
                bh = bat.get("health") or {}
                h_txt = f", health {bh.get('health_pct')}% ({bh.get('cycle_count')} cycles)" if bh.get("available") else ""
                lines.append(f"- Battery: {bat.get('percent')}% ({'Plugged in' if bat.get('plugged_in') else 'On battery'}{h_txt})")
            if procs:
                top_str = ", ".join(f"{p['name']} ({p['ram_mb']} MB)" for p in procs[:5])
                lines.append(f"- Top RAM consumers: {top_str}")

        elif t == "get_battery_health":
            if out.get("available"):
                lines.append(
                    f"Battery Health Report: {out.get('health_pct')}% health ({out.get('condition')}, {out.get('wear_pct')}% wear).\n"
                    f"Design capacity: {out.get('design_capacity_mwh')} mWh | Full charge capacity: {out.get('full_charge_capacity_mwh')} mWh | Cycle count: {out.get('cycle_count')}."
                )
            else:
                lines.append(f"Battery report unavailable: {out.get('error', 'No battery detected')}.")

        elif t == "diagnose_network":
            w = out.get("wifi") or {}
            gw = out.get("gateway_test") or {}
            net = out.get("internet_test") or {}
            dns = out.get("dns_test") or {}
            tr = out.get("traffic") or {}
            lines.append(
                f"Wi-Fi & Network Diagnostics ({out.get('status', 'unknown').upper()}):\n"
                f"- SSID: {w.get('ssid') or 'N/A'} | Signal: {w.get('signal_pct')}% | Band/Radio: {w.get('band') or w.get('radio_type') or 'N/A'} | Channel: {w.get('channel') or 'N/A'}\n"
                f"- Gateway ({out.get('gateway') or 'N/A'}): {'Reachable' if gw.get('reachable') else 'Unreachable'} ({gw.get('latency_ms')} ms, {gw.get('packet_loss_pct', 0)}% loss)\n"
                f"- Internet (1.1.1.1): {'Online' if out.get('internet_ok') else 'Offline'} ({net.get('latency_ms')} ms, {net.get('packet_loss_pct', 0)}% loss)\n"
                f"- DNS Resolution: {'OK' if out.get('dns_ok') else 'Failed'} ({dns.get('latency_ms')} ms)\n"
                f"- Live Traffic: Download {tr.get('rx_kbps')} kbps / Upload {tr.get('tx_kbps')} kbps"
            )
            if out.get("issues"):
                lines.append("Detected issues: " + "; ".join(out["issues"]))

        elif t == "security_overview":
            d = out.get("defender") or {}
            fw = out.get("firewall") or []
            flagged = out.get("flagged_processes") or []
            lines.append(
                f"Security Overview:\n"
                f"- Windows Defender: Antivirus={'Enabled' if d.get('AntivirusEnabled') else 'Disabled'}, Real-Time Protection={'On' if d.get('RealTimeProtectionEnabled') else 'Off'}, Signature={d.get('AntivirusSignatureVersion', 'Unknown')}\n"
                f"- Firewall Profiles: {len(fw)} checked ({', '.join(f.get('Name','') + ':' + ('On' if f.get('Enabled') else 'Off') for f in fw)})\n"
                f"- Connected USB devices: {len(out.get('usb_devices', []))} | Active network connections: {len(out.get('connections', []))}\n"
                f"- Flagged processes for review: {len(flagged)}"
            )
            if flagged:
                lines.append("Processes needing review (not confirmed malware): " + ", ".join(f"{p['name']} ({p['review_reason']})" for p in flagged[:4]))

        elif t == "launch_app":
            lines.append(f"Opened {out.get('app')} successfully (target: {out.get('target')}).")

        elif t == "list_running_apps":
            apps = [a for a in (out.get("apps") or []) if a.get("window_title")][:8]
            lines.append("Active windowed apps: " + (", ".join(f"{a['name']} ({a['ram_mb']} MB)" for a in apps) or "None"))

        elif t == "search_files":
            matches = out.get("matches") or []
            lines.append(f"Found {len(matches)} matching file(s): " + (", ".join(m["path"] for m in matches[:6]) if matches else "None found in authorized folders."))

        elif t == "get_clipboard":
            txt = out.get("text", "")
            lines.append(f"Clipboard ({out.get('chars', 0)} chars): {txt[:400]}" if txt else "Clipboard is currently empty.")

        elif t == "trigger_emergency_stop":
            lines.append("Emergency Stop is now ACTIVE. All running AI tasks, voice listening, screen streaming, and scheduled jobs have been halted.")

        elif t == "run_repair_workflow":
            rep = out.get("report") or {}
            lines.append(f"Repair '{rep.get('problem_detected')}' status: {rep.get('status')}. Verification: {rep.get('verification_results')}")

        else:
            lines.append(f"Completed '{t}' ({verification.get('status')}): {json.dumps(out, default=str)[:500]}")

    return "\n\n".join(lines) if lines else f"Objective '{plan.get('objective')}' completed ({verification.get('status')})."


class HybridBrain:
    def _effective_language(self) -> str:
        cfg = load_config()
        for p in memory.get_preferences():
            if p["key"] == "language" and p["value"] in ("en", "ml"):
                return p["value"]
        return cfg.ai_language if cfg.ai_language in ("en", "ml") else "en"

    def provider_status(self) -> Dict[str, Any]:
        cfg = load_config()
        ol = ollama_engine.health()
        or_st = openrouter_engine.status()
        active = "offline_unavailable"
        if cfg.offline_only or cfg.ai_provider_preference == "ollama":
            active = f"ollama ({cfg.ollama_model})" if ol["running"] else "ollama (offline/stopped)"
        elif cfg.ai_provider_preference == "openrouter":
            if or_st["configured"] and or_st["internet_available"]:
                active = f"openrouter ({cfg.openrouter_model})"
            elif ol["running"]:
                active = f"ollama fallback ({cfg.ollama_model})"
        else:
            if or_st["configured"] and or_st["internet_available"]:
                active = f"openrouter ({cfg.openrouter_model})"
            elif ol["running"]:
                active = f"ollama ({cfg.ollama_model})"

        return {
            "active_provider": active,
            "language": self._effective_language(),
            "offline_only": cfg.offline_only,
            "preference": cfg.ai_provider_preference,
            "ollama": ol,
            "openrouter": or_st,
            "agents": SPECIALIZED_AGENTS,
        }

    def _call_llm(self, messages: List[Dict[str, str]], mode: Optional[str] = None, json_mode: bool = False) -> Dict[str, Any]:
        cfg = load_config()
        pref = mode or cfg.ai_provider_preference
        try_online = (not cfg.offline_only) and pref in ("auto", "openrouter") and openrouter_engine.has_key()

        if try_online:
            res = openrouter_engine.chat(messages)
            if res.get("ok"):
                return res
            fallback_reason = res.get("error", "OpenRouter unavailable")
            ol_res = ollama_engine.chat(messages, json_mode=json_mode)
            if ol_res.get("ok"):
                ol_res["fallback_from"] = f"openrouter ({fallback_reason})"
                return ol_res
            return {"ok": False, "error": f"Online AI failed ({fallback_reason}) and Offline Ollama failed ({ol_res.get('error')})."}

        return ollama_engine.chat(messages, json_mode=json_mode)

    @staticmethod
    def _parse_json_plan(text: str) -> Dict[str, Any]:
        cleaned = text.strip()
        if "```" in cleaned:
            cleaned = cleaned.replace("```json", "").replace("```", "").strip()
        try:
            obj = json.loads(cleaned)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
        return {"agent": "Main Coordinator", "objective": "Conversational response", "steps": [], "direct_reply": text}

    def _handle_followup(self, followup_type: str, conversation_id: str) -> str:
        if followup_type == "last_action":
            tasks = memory.list_tasks(3)
            if not tasks:
                return "No tasks have been recorded yet in this session."
            t = tasks[0]
            return (
                f"My last action was handled by {t['agent']} for: \"{t['instruction']}\".\n"
                f"Status: {t['status']} (Verified: {'Yes' if t['verified'] else 'No'})."
            )
        if followup_type == "explain_last":
            msgs = [m for m in memory.get_messages(conversation_id, 10) if m["role"] == "assistant"]
            if not msgs:
                return "There is no previous PATRIK response yet to re-explain."
            last_text = msgs[-1]["content"]
            if contains_malayalam(last_text):
                tasks = memory.list_tasks(2)
                if tasks:
                    t = tasks[0]
                    return f"In simple English: I ran '{t['instruction']}' via {t['agent']}. Status: {t['status']}. Ask 'check everything' or 'check my laptop performance' for fresh English details."
            return f"In simple English:\n{last_text}"
        return ""

    def process_instruction(
        self,
        instruction: str,
        conversation_id: str = "default",
        mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        task_id = str(uuid.uuid4())[:10]
        clean_msg = instruction.strip()
        if not clean_msg:
            return {"ok": False, "error": "Instruction cannot be empty."}

        if emergency_stop.is_active() and "emergency stop" not in clean_msg.lower() and "stop everything" not in clean_msg.lower():
            return {
                "ok": False,
                "blocked": True,
                "reply": "Emergency Stop is currently active. Click RESUME PATRIK before running new tasks.",
                "task_id": task_id,
            }

        lang = self._effective_language()
        user_wrote_ml = contains_malayalam(clean_msg)
        allow_ml = (lang == "ml") or user_wrote_ml

        hist = memory.get_messages(conversation_id, limit=8)
        memory.add_message(conversation_id, "user", clean_msg)

        # Steps 1-4: Intent Recognition & Planning with Conversation Context
        fast_plan = fast_intent_plan(clean_msg, history=hist)
        if allow_ml and fast_plan and fast_plan.get("objective") in ("Local briefing", "Greeting"):
            fast_plan = None
        used_provider = "deterministic_router"
        fallback_note = ""

        if fast_plan:
            plan = validate_plan(fast_plan)
        else:
            llm_msgs = build_planner_prompt(clean_msg, history=hist, language=("ml" if allow_ml else "en"))
            plan_res = self._call_llm(llm_msgs, mode=mode, json_mode=True)
            if not plan_res.get("ok"):
                err_reply = f"AI engine unavailable: {plan_res.get('error', 'Unknown error')}"
                memory.add_message(conversation_id, "assistant", err_reply, provider="none", agent="Main Coordinator")
                memory.save_task(task_id, clean_msg, "Main Coordinator", "failed", [], {"error": err_reply}, False)
                return {"ok": False, "task_id": task_id, "reply": err_reply, "error": err_reply}
            used_provider = f"{plan_res.get('provider')}:{plan_res.get('model')}"
            fallback_note = plan_res.get("fallback_from", "")
            plan = validate_plan(self._parse_json_plan(plan_res.get("content", "")))

        from core.intent_guard import allowed_steps
        if not allowed_steps(clean_msg, plan["steps"], deterministic=bool(fast_plan)):
            plan = {"agent": "Main Coordinator", "objective": "Safety check", "steps": [], "direct_reply": "I could not safely match that request to a supported action. No settings were changed. Use the relevant dashboard control or give a more specific instruction."}
        agent_name = plan["agent"]
        step_results: List[Dict[str, Any]] = []
        if plan["steps"]:
            step_results = task_executor.execute_steps(plan["steps"])

        verification = verify_execution(plan, step_results)

        # Step 10: Synthesize Clear, Verified Response
        if plan.get("followup_type"):
            final_reply = self._handle_followup(plan["followup_type"], conversation_id)
        elif not plan["steps"]:
            candidate = plan.get("direct_reply", "")
            if candidate and not is_corrupted_or_repetitive(candidate) and (allow_ml or not contains_malayalam(candidate)):
                final_reply = candidate
            else:
                sys_p = (
                    PATRIK_STYLE
                    + ("Respond in Malayalam." if allow_ml else "Respond ONLY in clear, simple English. Do NOT output Malayalam.")
                )
                convo = [{"role": "system", "content": sys_p}] + [{"role": m["role"], "content": m["content"]} for m in hist[-4:]] + [{"role": "user", "content": clean_msg}]
                ans = self._call_llm(convo, mode=mode, json_mode=False)
                raw_ans = ans.get("content", "") if ans.get("ok") else ""
                if raw_ans and not is_corrupted_or_repetitive(raw_ans) and (allow_ml or not contains_malayalam(raw_ans)):
                    used_provider = f"{ans.get('provider')}:{ans.get('model')}"
                    fallback_note = ans.get("fallback_from", fallback_note)
                    final_reply = raw_ans
                else:
                    final_reply = "I am PATRIK, your Windows assistant. Ask me to check your laptop health, RAM usage, battery, Wi-Fi, security, or open/close apps."
        else:
            # Always build deterministic accurate English report first (prevents dropped numbers, Malayalam loops, and 90s timeouts!)
            final_reply = _format_deterministic_report(plan, step_results, verification)
            if allow_ml and lang == "ml":
                tr_res = self._call_llm(
                    [{"role": "system", "content": "Translate the following verified diagnostic report accurately into Malayalam without dropping numbers."}, {"role": "user", "content": final_reply}],
                    mode=mode,
                    json_mode=False,
                )
                if tr_res.get("ok") and not is_corrupted_or_repetitive(tr_res.get("content", "")):
                    final_reply = tr_res["content"]

        if fallback_note:
            final_reply = f"[Fallback active from {fallback_note}]\n{final_reply}"

        memory.add_message(
            conversation_id,
            "assistant",
            final_reply,
            provider=used_provider,
            agent=agent_name,
            meta={"task_id": task_id, "verification": verification},
        )
        memory.save_task(
            task_id=task_id,
            instruction=clean_msg,
            agent=agent_name,
            status=verification["status"],
            plan=plan["steps"],
            result={"results": step_results, "verification": verification},
            verified=verification["verified"],
        )
        log_audit("brain", "task_processed", verification["status"], {"task_id": task_id, "agent": agent_name, "provider": used_provider})

        return {
            "ok": True,
            "task_id": task_id,
            "agent": agent_name,
            "provider": used_provider,
            "fallback_from": fallback_note,
            "language": lang,
            "objective": plan["objective"],
            "plan": plan["steps"],
            "results": step_results,
            "verification": verification,
            "reply": final_reply,
        }


brain = HybridBrain()
