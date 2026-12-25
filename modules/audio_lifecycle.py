"""Serialize PortAudio initialization and termination across audio users."""
from threading import RLock

_lock = RLock()


def create_audio(module):
    with _lock:
        return module.PyAudio()


def release_audio(instance):
    with _lock:
        instance.terminate()
