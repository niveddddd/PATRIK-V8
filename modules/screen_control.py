"""Live Screen Capture, OCR, and Credential-Screen Guard."""
from __future__ import annotations

import ctypes
import io
import time
from pathlib import Path
from typing import Any, Dict

import mss
from PIL import Image

from config import DATA_DIR, load_config
from core.logger import log_audit
from core.state import emergency_stop
from engines.vision_engine import vision_engine
from modules.windows_control import get_active_window_info

SHOT_DIR = DATA_DIR / "screenshots"
SHOT_DIR.mkdir(parents=True, exist_ok=True)


def _is_secure_or_locked_desktop() -> bool:
    """Detects whether Windows workstation is locked or on a protected credential desktop."""
    try:
        user32 = ctypes.windll.user32
        user32.OpenInputDesktop.restype = ctypes.c_void_p
        hdesk = user32.OpenInputDesktop(0, False, 0x0001)
        if not hdesk:
            return True
        name = ctypes.create_unicode_buffer(256)
        needed = ctypes.c_ulong(0)
        ok = user32.GetUserObjectInformationW(ctypes.c_void_p(hdesk), 2, name, ctypes.sizeof(name), ctypes.byref(needed))
        user32.CloseDesktop(ctypes.c_void_p(hdesk))
        if not ok:
            return True
        desk_name = name.value.lower()
        return desk_name != "default"
    except Exception:
        return True


def capture_screen_bytes(quality: int = 75, max_width: int = 1280, fmt: str = "JPEG") -> Dict[str, Any]:
    if emergency_stop.is_active():
        return {"ok": False, "error": "Emergency Stop is active. Screen capture disabled."}
    if _is_secure_or_locked_desktop():
        return {"ok": False, "protected": True, "error": "Desktop is locked or showing a protected credential screen."}

    try:
        with mss.mss() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            raw = sct.grab(mon)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            if max_width and img.width > max_width:
                ratio = max_width / float(img.width)
                img = img.resize((max_width, int(img.height * ratio)), Image.Resampling.BILINEAR)
            buf = io.BytesIO()
            if fmt.upper() == "PNG":
                img.save(buf, format="PNG", optimize=True)
                mime = "image/png"
            else:
                img.save(buf, format="JPEG", quality=max(20, min(95, int(quality))))
                mime = "image/jpeg"
            return {
                "ok": True,
                "bytes": buf.getvalue(),
                "mime": mime,
                "width": img.width,
                "height": img.height,
                "active_window": get_active_window_info().get("title", ""),
            }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def capture_and_analyze(prompt: str = "Extract visible text and summarize active UI.") -> Dict[str, Any]:
    res = capture_screen_bytes(quality=90, max_width=1600, fmt="PNG")
    if not res.get("ok"):
        return res
    out_file = SHOT_DIR / f"ocr_{int(time.time())}.png"
    out_file.write_bytes(res["bytes"])
    try:
        analysis = vision_engine.analyze_image(out_file, prompt=prompt)
        log_audit("screen_control", "capture_and_analyze", "ok", {"window": res.get("active_window", "")})
        return {
            "ok": True,
            "active_window": res.get("active_window", ""),
            "width": res["width"],
            "height": res["height"],
            **analysis,
        }
    finally:
        # Clean temporary OCR screenshot automatically
        try:
            out_file.unlink(missing_ok=True)
        except Exception:
            pass
