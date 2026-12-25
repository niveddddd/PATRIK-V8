import pytest
from core.guardian_challenge import Challenges
from modules.guardian_voice import recognize_windows


def test_challenge_single_use():
    c=Challenges(); t=c.issue('register','session',b'abc')
    assert c.consume(t,'register','session')==b'abc'
    with pytest.raises(ValueError): c.consume(t,'register','session')


def test_wrong_session_or_purpose():
    c=Challenges(); t=c.issue('register','session',b'abc')
    with pytest.raises(ValueError): c.consume(t,'register','other')
    t=c.issue('register','session',b'abc')
    with pytest.raises(ValueError): c.consume(t,'login','session')


def test_expiry_and_capacity():
    now=[0]; c=Challenges(ttl=3,limit=1,clock=lambda:now[0]); t=c.issue('login','x',b'a')
    with pytest.raises(ValueError): c.issue('login','x',b'b')
    now[0]=3
    with pytest.raises(ValueError): c.consume(t,'login','x')
    assert c.issue('login','x',b'c')


def test_voice_not_windows(monkeypatch):
    import modules.guardian_voice as gv
    # Replace module os binding rather than changing global platform state.
    from types import SimpleNamespace
    monkeypatch.setattr(gv,'os',SimpleNamespace(name='posix'))
    assert recognize_windows()['ok'] is False
