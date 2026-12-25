"""Offline AI Engine backed by local Ollama server with repetition & fallback guards."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

import requests

from config import load_config
from core.logger import logger


def is_corrupted_or_repetitive(text: str) -> bool:
    """Detects degenerate token/phrase repetition loops from small quantized models."""
    if not text or len(text.strip()) < 10:
        return False
    words = re.findall(r"\S+", text)
    if len(words) >= 12:
        # Check if same word repeats 5+ times consecutively or >45% of all tokens
        streak = 1
        for i in range(1, len(words)):
            if words[i] == words[i - 1]:
                streak += 1
                if streak >= 5:
                    return True
            else:
                streak = 1
        unique_ratio = len(set(words)) / len(words)
        if len(words) >= 24 and unique_ratio < 0.28:
            return True
    return False


def contains_malayalam(text: str) -> bool:
    return bool(re.search(r"[\u0D00-\u0D7F]", text or ""))


class OllamaEngine:
    def __init__(self) -> None:
        self.last_error: str = ""

    def health(self) -> Dict[str, Any]:
        cfg = load_config()
        try:
            r = requests.get(f"{cfg.ollama_url}/api/tags", timeout=2.5)
            r.raise_for_status()
            models = [m.get("name") for m in r.json().get("models", []) if m.get("name")]
            self.last_error = ""
            return {
                "running": True,
                "url": cfg.ollama_url,
                "models": models,
                "selected_model": cfg.ollama_model,
                "fallback_model": cfg.ollama_fallback_model,
                "selected_available": cfg.ollama_model in models,
            }
        except Exception as exc:
            self.last_error = str(exc)
            return {
                "running": False,
                "url": cfg.ollama_url,
                "models": [],
                "selected_model": cfg.ollama_model,
                "fallback_model": cfg.ollama_fallback_model,
                "selected_available": False,
                "error": str(exc),
            }

    def chat(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        json_mode: bool = False,
        timeout: float | tuple[float, float] = 90,
        num_predict: int = 450,
        allow_redirects: bool = True,
        retry_fallback: bool = True,
        base_url: str | None = None,
    ) -> Dict[str, Any]:
        cfg = load_config()
        target_model = model or cfg.ollama_model
        payload: Dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "stream": False,
            "options": {
                "temperature": 0.15,
                "repeat_penalty": 1.18,
                "repeat_last_n": 128,
                "num_predict": num_predict,
                "num_ctx": 4096,
            },
        }
        def post():
            if base_url is None:
                return requests.post(f"{cfg.ollama_url}/api/chat", json=payload, timeout=timeout, allow_redirects=allow_redirects)
            with requests.Session() as local_session:
                local_session.trust_env = False
                return local_session.post(f"{base_url.rstrip('/')}/api/chat", json=payload, timeout=timeout, allow_redirects=False)

        if json_mode:
            payload["format"] = "json"
        try:
            r = post()
            if retry_fallback and r.status_code == 404 and cfg.ollama_fallback_model and target_model != cfg.ollama_fallback_model:
                target_model = cfg.ollama_fallback_model
                payload["model"] = target_model
                r = post()
            r.raise_for_status()
            data = r.json()
            content = data.get("message", {}).get("content", "")
            self.last_error = ""
            return {
                "ok": True,
                "provider": "ollama",
                "model": target_model,
                "content": content,
                "eval_count": data.get("eval_count", 0),
                "prompt_eval_count": data.get("prompt_eval_count", 0),
            }
        except Exception as exc:
            self.last_error = str(exc)
            logger.warning("Ollama chat failed (%s): %s", target_model, exc)
            # Retry once with fallback model if primary timed out / failed
            if retry_fallback and cfg.ollama_fallback_model and target_model != cfg.ollama_fallback_model:
                try:
                    payload["model"] = cfg.ollama_fallback_model
                    r = post()
                    r.raise_for_status()
                    data = r.json()
                    return {
                        "ok": True,
                        "provider": "ollama",
                        "model": cfg.ollama_fallback_model,
                        "content": data.get("message", {}).get("content", ""),
                        "fallback_from": f"{target_model} ({exc})",
                    }
                except Exception as exc2:
                    return {"ok": False, "provider": "ollama", "model": target_model, "error": f"{exc}; fallback failed: {exc2}"}
            return {"ok": False, "provider": "ollama", "model": target_model, "error": str(exc)}


ollama_engine = OllamaEngine()
