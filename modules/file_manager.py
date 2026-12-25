"""Intelligent File Manager strictly scoped to authorized directories with Recycle Bin safety."""
from __future__ import annotations

import hashlib
import os
import shutil
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from send2trash import send2trash

from config import BACKUPS_DIR, is_path_authorized, load_config
from core.logger import log_audit
from core.permissions import permission_manager


class FileManager:
    @staticmethod
    def _ensure_authorized(path_str: str) -> Path:
        cfg = load_config()
        if not is_path_authorized(path_str, cfg.authorized_dirs, cfg.blocked_paths):
            raise PermissionError(f"Path '{path_str}' is outside authorized directories or in a blocked path.")
        return Path(path_str).expanduser().resolve()

    def browse(self, directory: Optional[str] = None, ext_filter: str = "") -> Dict[str, Any]:
        cfg = load_config()
        target = Path(directory).expanduser().resolve() if directory else Path(cfg.authorized_dirs[0]).resolve()
        self._ensure_authorized(str(target))
        if not target.exists() or not target.is_dir():
            return {"ok": False, "error": f"Directory not found: {target}"}

        entries: List[Dict[str, Any]] = []
        ext_norm = ext_filter.strip().lower().lstrip(".")
        for item in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            if ext_norm and item.is_file() and item.suffix.lower().lstrip(".") != ext_norm:
                continue
            try:
                st = item.stat()
                entries.append({
                    "name": item.name,
                    "path": str(item),
                    "is_dir": item.is_dir(),
                    "size_bytes": 0 if item.is_dir() else st.st_size,
                    "ext": item.suffix.lower(),
                    "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                })
            except Exception:
                continue

        return {
            "ok": True,
            "current_dir": str(target),
            "parent_dir": str(target.parent) if is_path_authorized(target.parent, cfg.authorized_dirs, cfg.blocked_paths) else None,
            "authorized_roots": cfg.authorized_dirs,
            "entries": entries[:300],
        }

    def search(self, query: str, directory: Optional[str] = None, ext: str = "", limit: int = 80) -> Dict[str, Any]:
        cfg = load_config()
        roots = [self._ensure_authorized(directory)] if directory else [Path(r).resolve() for r in cfg.authorized_dirs if Path(r).exists()]
        q = query.strip().lower()
        ext_norm = ext.strip().lower().lstrip(".")
        hits: List[Dict[str, Any]] = []

        for root in roots:
            for r, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__", ".venv", "venv312")]
                for fn in files:
                    if ext_norm and not fn.lower().endswith("." + ext_norm):
                        continue
                    if q and q not in fn.lower():
                        continue
                    p = Path(r) / fn
                    try:
                        st = p.stat()
                        hits.append({
                            "name": fn,
                            "path": str(p),
                            "size_bytes": st.st_size,
                            "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                        })
                    except Exception:
                        continue
                    if len(hits) >= limit:
                        return {"ok": True, "matches": hits}
        return {"ok": True, "matches": hits}

    def preview(self, file_path: str, max_chars: int = 12000) -> Dict[str, Any]:
        p = self._ensure_authorized(file_path)
        if not p.exists() or not p.is_file():
            return {"ok": False, "error": "File not found."}
        st = p.stat()
        ext = p.suffix.lower()
        text_exts = {".txt", ".md", ".py", ".js", ".ts", ".json", ".html", ".css", ".log", ".csv", ".ps1", ".bat", ".yaml", ".yml", ".ini", ".toml"}
        if ext in text_exts or st.st_size < 100_000:
            try:
                content = p.read_text(encoding="utf-8", errors="replace")[:max_chars]
                return {"ok": True, "path": str(p), "size_bytes": st.st_size, "is_text": True, "content": content}
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
        return {"ok": True, "path": str(p), "size_bytes": st.st_size, "is_text": False, "content": f"Binary file ({ext}, {st.st_size} bytes)."}

    def create_file(self, file_path: str, content: str = "", overwrite: bool = False) -> Dict[str, Any]:
        p = self._ensure_authorized(file_path)
        if p.exists() and not overwrite:
            req = permission_manager.request_approval(
                action_name="overwrite_file",
                level=2,
                risk="confirm",
                summary=f"Overwrite existing file {p}?",
                params={"path": str(p)},
                executor_fn=lambda: self._write_file_inner(p, content),
            )
            return {"ok": True, "requires_approval": True, "approval_request": req}
        return self._write_file_inner(p, content)

    @staticmethod
    def _write_file_inner(p: Path, content: str) -> Dict[str, Any]:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        log_audit("file_manager", "write_file", "ok", {"path": str(p)})
        return {"ok": True, "path": str(p), "bytes": len(content.encode("utf-8"))}

    def rename_or_move(self, src: str, dst: str, copy_only: bool = False) -> Dict[str, Any]:
        s = self._ensure_authorized(src)
        d = self._ensure_authorized(dst)
        if not s.exists():
            return {"ok": False, "error": f"Source not found: {s}"}
        if d.exists():
            return {"ok": False, "error": f"Destination already exists: {d}"}
        d.parent.mkdir(parents=True, exist_ok=True)
        if copy_only:
            if s.is_dir():
                shutil.copytree(s, d)
            else:
                shutil.copy2(s, d)
            log_audit("file_manager", "copy", "ok", {"src": str(s), "dst": str(d)})
            return {"ok": True, "action": "copy", "src": str(s), "dst": str(d)}
        shutil.move(str(s), str(d))
        log_audit("file_manager", "move", "ok", {"src": str(s), "dst": str(d)})
        return {"ok": True, "action": "move", "src": str(s), "dst": str(d)}

    def delete_to_recycle_bin(self, file_path: str, confirmed: bool = False) -> Dict[str, Any]:
        p = self._ensure_authorized(file_path)
        if not p.exists():
            return {"ok": False, "error": "Target not found."}
        if not confirmed:
            req = permission_manager.request_approval(
                action_name="recycle_file",
                level=2,
                risk="confirm",
                summary=f"Move '{p.name}' ({p}) to Windows Recycle Bin?",
                params={"path": str(p)},
                executor_fn=lambda: self._do_recycle(p),
            )
            return {"ok": True, "requires_approval": True, "approval_request": req}
        return self._do_recycle(p)

    @staticmethod
    def _do_recycle(p: Path) -> Dict[str, Any]:
        send2trash(str(p))
        log_audit("file_manager", "recycle", "ok", {"path": str(p)})
        return {"ok": True, "recycled": str(p)}

    def storage_analysis(self, directory: Optional[str] = None) -> Dict[str, Any]:
        cfg = load_config()
        root = self._ensure_authorized(directory) if directory else Path(cfg.authorized_dirs[0]).resolve()
        total_bytes = 0
        by_ext: Dict[str, int] = defaultdict(int)
        large_files: List[Dict[str, Any]] = []
        size_groups: Dict[int, List[Path]] = defaultdict(list)

        count = 0
        for r, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__", ".venv")]
            for fn in files:
                count += 1
                if count > 8000:
                    break
                p = Path(r) / fn
                try:
                    sz = p.stat().st_size
                    total_bytes += sz
                    by_ext[p.suffix.lower() or "(no ext)"] += sz
                    if sz >= 10 * 1024 * 1024:
                        large_files.append({"name": fn, "path": str(p), "size_mb": round(sz / (1024 ** 2), 2)})
                    if 1024 <= sz <= 50 * 1024 * 1024:
                        size_groups[sz].append(p)
                except Exception:
                    continue

        large_files.sort(key=lambda x: x["size_mb"], reverse=True)

        # Duplicate check among same-size files
        duplicates: List[Dict[str, Any]] = []
        for sz, paths in list(size_groups.items()):
            if len(paths) < 2:
                continue
            hashes: Dict[str, List[str]] = defaultdict(list)
            for p in paths[:20]:
                try:
                    h = hashlib.sha256(p.read_bytes()[:262144]).hexdigest()
                    hashes[h].append(str(p))
                except Exception:
                    continue
            for h, group in hashes.items():
                if len(group) > 1:
                    duplicates.append({"size_mb": round(sz / (1024 ** 2), 3), "files": group})
            if len(duplicates) >= 25:
                break

        ext_summary = [
            {"ext": k, "size_mb": round(v / (1024 ** 2), 2)}
            for k, v in sorted(by_ext.items(), key=lambda kv: kv[1], reverse=True)[:12]
        ]
        return {
            "ok": True,
            "root": str(root),
            "files_scanned": count,
            "total_mb": round(total_bytes / (1024 ** 2), 2),
            "by_extension": ext_summary,
            "large_files": large_files[:25],
            "duplicates": duplicates[:20],
        }

    def backup_path(self, target_path: str) -> Dict[str, Any]:
        p = self._ensure_authorized(target_path)
        if not p.exists():
            return {"ok": False, "error": "Target not found."}
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = BACKUPS_DIR / f"{p.name}_{stamp}"
        if p.is_dir():
            shutil.make_archive(str(dest), "zip", str(p))
            archive = str(dest) + ".zip"
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dest)
            archive = str(dest)
        log_audit("file_manager", "backup", "ok", {"src": str(p), "backup": archive})
        return {"ok": True, "backup_path": archive}


file_manager = FileManager()
