"""Online AI Engine backed by OpenRouter with secure Windows Credential Manager key storage."""
from __future__ import annotations

import socket
from typing import Any, Dict, List, Optional

import requests

from config import SecretStore, load_config
from core.logger import logger

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
KEY_NAME = "openrouter_api_key"


class OpenRouterEngine:
    def __init__(self) -> None:
        self.last_error: str = ""
        self.total_prompt_tokens: int = 0
        self.total_completion_tokens: int = 0
        self.requests_count: int = 0

    @staticmethod
    def has_key() -> bool:
        return bool(SecretStore.get(KEY_NAME))

    @staticmethod
    def set_key(api_key: str) -> bool:
        return SecretStore.set(KEY_NAME, api_key.strip())

    @staticmethod
    def delete_key() -> bool:
        return SecretStore.delete(KEY_NAME)

    @staticmethod
    def internet_available() -> bool:
        try:
            with socket.create_connection(("1.1.1.1", 443), timeout=2.0):
                return True
        except Exception:
            return False

    def status(self) -> Dict[str, Any]:
        cfg = load_config()
        return {
            "configured": self.has_key(),
            "offline_only": cfg.offline_only,
            "internet_available": False if cfg.offline_only else self.internet_available(),
            "model": cfg.openrouter_model,
            "usage": {
                "requests": self.requests_count,
                "prompt_tokens": self.total_prompt_tokens,
                "completion_tokens": self.total_completion_tokens,
            },
            "last_error": self.last_error,
        }

    def chat(
        self,
        messages: List[Dict[str, Any]],
        model: Optional[str] = None,
        timeout: int = 60,
    ) -> Dict[str, Any]:
        cfg = load_config()
        if cfg.offline_only:
            return {"ok": False, "provider": "openrouter", "error": "Offline-only mode is enabled."}

        api_key = SecretStore.get(KEY_NAME)
        if not api_key:
            return {"ok": False, "provider": "openrouter", "error": "OpenRouter API key is not configured."}

        if not self.internet_available():
            return {"ok": False, "provider": "openrouter", "error": "Internet connection unavailable."}

        target_model = model or cfg.openrouter_model
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "http://localhost:8766",
            "X-Title": "PATRIK AI Ultimate",
        }
        payload = {"model": target_model, "messages": messages, "temperature": 0.2}
        try:
            r = requests.post(OPENROUTER_URL, headers=headers, json=payload, timeout=timeout)
            if r.status_code == 429:
                self.last_error = "OpenRouter rate limit reached (HTTP 429)."
                return {"ok": False, "provider": "openrouter", "rate_limited": True, "error": self.last_error}
            r.raise_for_status()
            data = r.json()
            content = data["choices"][0]["message"]["content"]
            usage = data.get("usage", {})
            self.requests_count += 1
            self.total_prompt_tokens += int(usage.get("prompt_tokens", 0) or 0)
            self.total_completion_tokens += int(usage.get("completion_tokens", 0) or 0)
            self.last_error = ""
            return {
                "ok": True,
                "provider": "openrouter",
                "model": target_model,
                "content": content,
                "usage": usage,
            }
        except Exception as exc:
            self.last_error = str(exc)
            logger.warning("OpenRouter chat failed: %s", exc)
            return {"ok": False, "provider": "openrouter", "model": target_model, "error": str(exc)}


openrouter_engine = OpenRouterEngine()
