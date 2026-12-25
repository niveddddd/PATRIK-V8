"""Vision & OCR Engine using Windows native WinRT OCR and optional configured vision models."""
from __future__ import annotations

import base64
import subprocess
from pathlib import Path
from typing import Any, Dict

import requests

from config import SecretStore, load_config
from core.logger import logger


class VisionEngine:
    """Separates text-only LLM from OCR / vision analysis (never assumes llama3.2:3b has vision)."""

    @staticmethod
    def extract_text_winrt(image_path: str | Path) -> Dict[str, Any]:
        p = Path(image_path).resolve()
        if not p.exists():
            return {"ok": False, "error": f"Image file not found: {p}"}

        ps_script = f"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {{
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
}})[0]

function Await($WinRtTask, $ResultType) {{
    $netTask = $asTaskGeneric.MakeGenericMethod($ResultType).Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}}

$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync('{str(p).replace("'", "''")}')) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$ocr = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
$result = Await ($ocr.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$result.Text
"""
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_script],
                capture_output=True,
                text=True,
                timeout=20,
            )
            if proc.returncode != 0:
                return {"ok": False, "engine": "winrt_ocr", "error": (proc.stderr or proc.stdout).strip()}
            text = proc.stdout.strip()
            return {"ok": True, "engine": "winrt_ocr", "text": text, "chars": len(text)}
        except Exception as exc:
            logger.warning("WinRT OCR failed: %s", exc)
            return {"ok": False, "engine": "winrt_ocr", "error": str(exc)}

    @staticmethod
    def analyze_image(image_path: str | Path, prompt: str = "Describe what is visible on screen.") -> Dict[str, Any]:
        cfg = load_config()
        p = Path(image_path).resolve()
        if not p.exists():
            return {"ok": False, "error": f"Image not found: {p}"}

        ocr = VisionEngine.extract_text_winrt(p)
        if cfg.vision_engine == "winrt_ocr" or not cfg.vision_model:
            return {
                "ok": ocr.get("ok", False),
                "engine": "winrt_ocr",
                "ocr_text": ocr.get("text", ""),
                "note": "Text extracted via local Windows WinRT OCR. Configure a dedicated vision model in Settings for visual UI reasoning.",
                "error": ocr.get("error", ""),
            }

        b64 = base64.b64encode(p.read_bytes()).decode("ascii")
        if cfg.vision_engine == "ollama_vision":
            try:
                r = requests.post(
                    f"{cfg.ollama_url}/api/chat",
                    json={
                        "model": cfg.vision_model,
                        "messages": [{"role": "user", "content": prompt, "images": [b64]}],
                        "stream": False,
                    },
                    timeout=90,
                )
                r.raise_for_status()
                return {
                    "ok": True,
                    "engine": "ollama_vision",
                    "model": cfg.vision_model,
                    "analysis": r.json().get("message", {}).get("content", ""),
                    "ocr_text": ocr.get("text", ""),
                }
            except Exception as exc:
                return {"ok": False, "engine": "ollama_vision", "error": str(exc), "ocr_text": ocr.get("text", "")}

        if cfg.vision_engine == "openrouter_vision":
            if cfg.offline_only:
                return {"ok": False, "engine": "openrouter_vision", "error": "Offline-only mode active.", "ocr_text": ocr.get("text", "")}
            key = SecretStore.get("openrouter_api_key")
            if not key:
                return {"ok": False, "engine": "openrouter_vision", "error": "OpenRouter key missing.", "ocr_text": ocr.get("text", "")}
            try:
                r = requests.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json={
                        "model": cfg.vision_model,
                        "messages": [
                            {
                                "role": "user",
                                "content": [
                                    {"type": "text", "text": prompt},
                                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                                ],
                            }
                        ],
                    },
                    timeout=60,
                )
                r.raise_for_status()
                return {
                    "ok": True,
                    "engine": "openrouter_vision",
                    "model": cfg.vision_model,
                    "analysis": r.json()["choices"][0]["message"]["content"],
                    "ocr_text": ocr.get("text", ""),
                }
            except Exception as exc:
                return {"ok": False, "engine": "openrouter_vision", "error": str(exc), "ocr_text": ocr.get("text", "")}

        return ocr


vision_engine = VisionEngine()
