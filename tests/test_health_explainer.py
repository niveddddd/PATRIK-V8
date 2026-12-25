from types import SimpleNamespace
from unittest.mock import Mock

from modules.health_explainer import build_health_brief

CFG = dict(cpu_alert_threshold=92, ram_alert_threshold=85, disk_low_gb_threshold=15,
           battery_low_threshold=20)
SAMPLE = {"memory": {"ram_pct": 91}, "system": {"hostname": "do-not-send"},
          "top_processes": [{"name": "private-process"}], "cpu": {"usage_pct": None}}


def test_local_model_gets_numeric_snapshot_only():
    engine = Mock()
    engine.chat.return_value = {"ok": True, "content": "Memory is high in this sample."}
    data = build_health_brief(SAMPLE, SimpleNamespace(**CFG, ollama_url="http://localhost:11434"), engine)
    assert data["provider"] == "ollama"
    args, kwargs = engine.chat.call_args
    assert kwargs["allow_redirects"] is False
    assert kwargs["retry_fallback"] is False
    assert kwargs["base_url"] == "http://localhost:11434"
    assert "do-not-send" not in repr(args) and "private-process" not in repr(args)
    assert data["readings"]["CPU use (%)"] is None


def test_external_ollama_is_never_called():
    engine = Mock()
    data = build_health_brief(SAMPLE, SimpleNamespace(**CFG, ollama_url="https://example.com"), engine)
    engine.chat.assert_not_called()
    assert data["provider"] == "built_in"
    assert "Task Manager" in data["findings"][0]


def test_error_falls_back_to_truthful_readings():
    engine = Mock()
    engine.chat.side_effect = TimeoutError
    data = build_health_brief({}, SimpleNamespace(**CFG, ollama_url="http://127.0.0.1:11434"), engine)
    assert data["provider"] == "built_in"
    assert all(value is None for value in data["readings"].values())
    assert "readings available" in data["findings"][0]
