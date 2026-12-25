"""Software Developer Agent Workspace: Scoped Code Analysis, Git, Tests, & Project Creation."""
from __future__ import annotations

import ast
import difflib
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from config import is_path_authorized, load_config
from core.logger import log_audit
from core.memory import memory
from core.permissions import permission_manager
from modules.file_manager import file_manager


class DeveloperWorkspace:
    def __init__(self) -> None:
        self._dev_servers: Dict[str, subprocess.Popen] = {}

    @staticmethod
    def _check_ws(workspace: str) -> Path:
        cfg = load_config()
        if not is_path_authorized(workspace, cfg.dev_workspaces, cfg.blocked_paths):
            raise PermissionError(f"Workspace '{workspace}' is not authorized (or is blocked).")
        return Path(workspace).expanduser().resolve()

    def create_project(self, base_workspace: str, project_name: str, template: str = "python") -> Dict[str, Any]:
        ws = self._check_ws(base_workspace)
        clean_name = "".join(c for c in project_name if c.isalnum() or c in ("-", "_")).strip()
        if not clean_name:
            return {"ok": False, "error": "Invalid project name."}
        proj = ws / clean_name
        if proj.exists():
            return {"ok": False, "error": f"Project folder already exists: {proj}"}
        proj.mkdir(parents=True)

        if template == "python":
            (proj / "main.py").write_text(
                'def greet(name: str) -> str:\n    return f"Hello, {name}!"\n\nif __name__ == "__main__":\n    print(greet("PATRIK"))\n',
                encoding="utf-8",
            )
            (proj / "test_main.py").write_text(
                'from main import greet\n\ndef test_greet():\n    assert greet("World") == "Hello, World!"\n',
                encoding="utf-8",
            )
            (proj / "README.md").write_text(f"# {clean_name}\n\nCreated by PATRIK Developer Agent.\n", encoding="utf-8")
        elif template == "web":
            (proj / "index.html").write_text(
                f"<!doctype html><html><head><title>{clean_name}</title><link rel='stylesheet' href='style.css'></head>"
                f"<body><h1>{clean_name}</h1><script src='app.js'></script></body></html>\n",
                encoding="utf-8",
            )
            (proj / "style.css").write_text("body{font-family:system-ui;background:#0b1220;color:#e2e8f0;padding:24px;}\n", encoding="utf-8")
            (proj / "app.js").write_text("console.log('Initialized');\n", encoding="utf-8")

        memory.add_dev_history(str(proj), "create_project", f"Created {template} project '{clean_name}'")
        log_audit("developer", "create_project", "ok", {"path": str(proj), "template": template})
        return {"ok": True, "project_path": str(proj), "template": template}

    def analyze_file(self, file_path: str) -> Dict[str, Any]:
        cfg = load_config()
        if not is_path_authorized(file_path, cfg.dev_workspaces, cfg.blocked_paths):
            return {"ok": False, "error": "File is outside authorized dev workspaces."}
        p = Path(file_path).resolve()
        if not p.exists():
            return {"ok": False, "error": "File does not exist."}
        code = p.read_text(encoding="utf-8", errors="replace")
        issues: List[Dict[str, Any]] = []
        symbols: List[str] = []

        if p.suffix.lower() == ".py":
            try:
                tree = ast.parse(code, filename=str(p))
                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        symbols.append(f"{type(node).__name__}: {node.name} (L{node.lineno})")
            except SyntaxError as exc:
                issues.append({"line": exc.lineno, "col": exc.offset, "message": exc.msg, "severity": "error"})

        return {
            "ok": True,
            "path": str(p),
            "lines": len(code.splitlines()),
            "symbols": symbols[:80],
            "syntax_issues": issues,
        }

    def preview_edit(self, file_path: str, new_content: str) -> Dict[str, Any]:
        cfg = load_config()
        if not is_path_authorized(file_path, cfg.dev_workspaces, cfg.blocked_paths):
            return {"ok": False, "error": "File outside authorized dev workspaces."}
        p = Path(file_path).resolve()
        old = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
        diff = "".join(
            difflib.unified_diff(
                old.splitlines(keepends=True),
                new_content.splitlines(keepends=True),
                fromfile=f"a/{p.name}",
                tofile=f"b/{p.name}",
            )
        )
        return {"ok": True, "path": str(p), "diff": diff or "(No changes)"}

    def apply_edit(self, file_path: str, new_content: str) -> Dict[str, Any]:
        cfg = load_config()
        if not is_path_authorized(file_path, cfg.dev_workspaces, cfg.blocked_paths):
            return {"ok": False, "error": "File outside authorized dev workspaces."}
        p = Path(file_path).resolve()
        if p.exists():
            file_manager.backup_path(str(p))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(new_content, encoding="utf-8")
        memory.add_dev_history(str(p.parent), "edit_file", f"Updated {p.name}")
        return {"ok": True, "path": str(p)}

    def git_status(self, workspace: str) -> Dict[str, Any]:
        ws = self._check_ws(workspace)
        try:
            st = subprocess.run(["git", "-C", str(ws), "status", "--short", "--branch"], capture_output=True, text=True, timeout=10)
            lg = subprocess.run(["git", "-C", str(ws), "log", "-n", "8", "--oneline"], capture_output=True, text=True, timeout=10)
            return {
                "ok": st.returncode == 0,
                "status": (st.stdout or st.stderr).strip(),
                "recent_commits": (lg.stdout or "").strip().splitlines(),
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def run_tests(self, workspace: str, target: str = "") -> Dict[str, Any]:
        ws = self._check_ws(workspace)
        cmd = [sys.executable, "-m", "pytest", "-v"]
        if target:
            t = self._check_ws(str(ws / target))
            cmd.append(str(t))
        try:
            proc = subprocess.run(cmd, cwd=str(ws), capture_output=True, text=True, timeout=120)
            memory.add_dev_history(str(ws), "run_tests", f"pytest exit={proc.returncode}")
            return {
                "ok": proc.returncode == 0,
                "exit_code": proc.returncode,
                "output": (proc.stdout + "\n" + proc.stderr)[-12000:],
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def inspect_dependencies(self, workspace: str) -> Dict[str, Any]:
        ws = self._check_ws(workspace)
        req = ws / "requirements.txt"
        pkg = ws / "package.json"
        return {
            "ok": True,
            "requirements_txt": req.read_text(encoding="utf-8", errors="replace").splitlines() if req.exists() else None,
            "package_json": pkg.read_text(encoding="utf-8", errors="replace")[:5000] if pkg.exists() else None,
        }

    def install_package(self, package_name: str) -> Dict[str, Any]:
        clean = "".join(c for c in package_name if c.isalnum() or c in ("-", "_", ".", "=", "<", ">"))
        if not clean:
            return {"ok": False, "error": "Invalid package specification."}
        req = permission_manager.request_approval(
            action_name="pip_install",
            level=3,
            risk="medium",
            summary=f"Install Python package '{clean}' into PATRIK venv?",
            params={"package": clean},
            executor_fn=lambda: self._do_pip_install(clean),
        )
        return {"ok": True, "requires_approval": True, "approval_request": req}

    @staticmethod
    def _do_pip_install(pkg: str) -> Dict[str, Any]:
        proc = subprocess.run([sys.executable, "-m", "pip", "install", pkg], capture_output=True, text=True, timeout=180)
        return {"ok": proc.returncode == 0, "exit_code": proc.returncode, "output": (proc.stdout + proc.stderr)[-8000:]}


developer_workspace = DeveloperWorkspace()
