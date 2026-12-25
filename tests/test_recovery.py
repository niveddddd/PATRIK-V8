import pytest
from modules.wake_word import WakeWordService
import modules.wake_word as wake
from modules.performance import performance_monitor
import psutil

def test_unavailable_swap(monkeypatch):
    def unavailable():
        raise RuntimeError("PDH unavailable")
    monkeypatch.setattr(psutil, "swap_memory", unavailable)
    assert performance_monitor.snapshot(False)["memory"]["swap_pct"] is None

def test_shutdown_preserves_preference(monkeypatch):
    listener = WakeWordService()
    monkeypatch.setattr(wake,"save_config",lambda _: pytest.fail("shutdown wrote preferences"))
    listener.stop(persist=False)
    assert listener._cancel.is_set()

def test_level_is_scalar_and_rate_limited(monkeypatch):
    listener = WakeWordService()
    events=[]
    monkeypatch.setattr(wake.event_bus,"emit_sync",lambda *args:events.append(args))
    listener._meter(126.23)
    listener._meter(128)
    assert events == [("mic_level",{"rms":126.2})]
