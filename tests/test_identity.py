import time
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from fastapi.testclient import TestClient
import app
from remote import google_login as google
from PhoneLink import link

def test_oauth_state_cookie_expiry_and_replay():
    google._pending['test']={'until':time.monotonic()+10,'cookie':'browser'}
    with pytest.raises(ValueError):google._take('test','different')
    google._take('test','browser')
    with pytest.raises(ValueError):google._take('test','browser')
    google._pending['expired']={'until':0,'cookie':'browser'}
    with pytest.raises(ValueError):google._take('expired','browser')

def test_google_nonce(monkeypatch):
    monkeypatch.setattr(google,'verify_oauth2_token',lambda *a,**kw:dict(sub='owner',email_verified=True,nonce='expected'))
    with pytest.raises(ValueError):google._verify('test','client','wrong')
    assert google._verify('test','client','expected')=='owner'

def test_google_no_automatic_link(monkeypatch):
    db={'google_web_id':'client','google_web_secret':'test'}
    monkeypatch.setattr(google.SecretStore,'get',db.get)
    origin='http://localhost:'+str(google.load_config().port)
    c=TestClient(app.app,base_url=origin,headers={'origin':origin})
    path='/api/v2/auth/google/begin'
    assert c.post(path,json={'action':'login'}).status_code==409
    assert c.post(path,json={'action':'link'}).status_code==401
    assert c.post(path,json={'action':'login'},headers={'origin':'https://example.org'}).status_code==403
    db['google_owner']='owner'
    monkeypatch.setattr(google.requests,'post',lambda *a,**kw:SimpleNamespace(raise_for_status=lambda:None,json=lambda:{'id_token':'test'}))
    from urllib.parse import urlsplit,parse_qs
    for sub in ['stranger','owner']:
        result=c.post(path,json={'action':'login'}).json()
        state=parse_qs(urlsplit(result['url']).query)['state'][0]
        monkeypatch.setattr(google,'_verify',Mock(return_value=sub))
        r=c.get('/api/v2/auth/google/callback',params={'state':state,'code':'test'},follow_redirects=False)
        assert ('patrik_sid' in r.cookies)==(sub=='owner')

def test_phone_auth_and_expiry(monkeypatch):
    monkeypatch.setattr(link,'ready',lambda:True)
    monkeypatch.setattr(link,'context',lambda ip:(None,None))
    s=link.Session('127.0.0.1',lambda label:True,lambda label:None)
    with pytest.raises(PermissionError):s.call({'cmd':'status'},'x','test')
    code=s.code
    key=s.call({'cmd':'pair','version':2},code,'test')['key']
    with pytest.raises(PermissionError):s.call({'cmd':'pair'},code,'test')
    req={'cmd':'status','seq':1,'ts':int(time.time())}
    assert 'cpu' in s.call(req,key,'test')
    with pytest.raises(PermissionError):s.call(req,key,'test')
    with pytest.raises(PermissionError):s.call(dict(req,seq=2,ts=0),key,'test')
    s.call(dict(req,cmd='disconnect',seq=3),key,'test')
    with pytest.raises(PermissionError):s.call(dict(req,seq=4),key,'test')
