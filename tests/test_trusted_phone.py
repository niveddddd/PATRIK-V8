import time
from unittest.mock import Mock
import pytest
from PhoneLink import trusted as t
from modules import screen_control,windows_control

@pytest.fixture
def phone(tmp_path,monkeypatch):
    monkeypatch.setattr(t,'STATE',tmp_path/'phone.dpapi')
    monkeypatch.setattr(t,'log_audit',Mock())
    return t.Trusted(t.identity('127.0.0.1'))

def test_store_and_restart(phone,monkeypatch):
    account=phone.call({'cmd':'enroll'},phone.code,'test')
    assert account['device'].encode() not in t.STATE.read_bytes()
    restored=t.Trusted(t.read())
    assert restored.pin==phone.pin
    with pytest.raises(PermissionError):
        restored.call({'cmd':'status'},account['key'],'test')
    d=dict(cmd='resume',seq=5,ts=int(time.time()))
    session=restored.call(d,account['device'],'test')
    with pytest.raises(PermissionError):
        restored.call(d,account['device'],'test')
    mock=Mock(return_value={'ok':True})
    monkeypatch.setattr(screen_control,'_is_secure_or_locked_desktop',lambda:False)
    monkeypatch.setattr(windows_control,'launch_application',mock)
    req=dict(cmd='open',seq=6,ts=int(time.time()),app='chrome')
    restored.call(req,session['key'],'test')
    mock.assert_called_once_with('chrome')
    with pytest.raises(PermissionError):restored.call(req,session['key'],'test')
    for i,cmd in enumerate(['shell','launch','send','clipboard','shutdown','pair'],start=7):
        with pytest.raises(PermissionError):
            restored.call(dict(req,cmd=cmd,seq=i),session['key'],'test')
    restored.closed=True
    with pytest.raises(PermissionError):restored.call(dict(req,seq=100),session['key'],'test')

def test_bad_code_limit(phone):
    code=phone.code
    for _ in range(5):
        with pytest.raises(PermissionError):phone.call(dict(cmd='enroll'),'wrong','test')
    with pytest.raises(PermissionError):phone.call(dict(cmd='enroll'),code,'test')
    assert not t.STATE.exists()

def test_expiry_and_failed_owner(phone,monkeypatch):
    monkeypatch.setattr(t.SecretStore,'get',lambda k:'owner')
    monkeypatch.setattr(t,'_verify',lambda *args:'other')
    with pytest.raises(PermissionError):phone.call(dict(cmd='enroll',idToken='example'),'','test')
    phone.deadline=0
    with pytest.raises(PermissionError):phone.call(dict(cmd='enroll'),phone.code,'test')
    assert not t.STATE.exists()
