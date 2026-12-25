"""Trusted phone transport. Enabled only by a signed-in local dashboard user."""
import base64
import hashlib
import hmac
import json
import os
import secrets
import ssl
import tempfile
import threading
import time
from pathlib import Path
import win32crypt
from cryptography.hazmat.primitives import serialization
from cryptography import x509
from fastapi import APIRouter, HTTPException, Request
from config import DATA_DIR, SecretStore
from core.logger import log_audit, logger
from core.state import emergency_stop
from PhoneLink import link
from remote.google_login import _verify

STATE = DATA_DIR / 'trusted-phone.dpapi'
PORT = 8780
LIFETIME = 90 * 86400
ALLOWED = frozenset('status ai media open search frame move click text scroll diagnose projects check'.split())


def save(record):
    blob = win32crypt.CryptProtectData(json.dumps(record).encode(), 'PATRIK trusted phone', None,None,None,1)
    temp = STATE.with_suffix('.pending')
    temp.write_bytes(blob)
    os.replace(temp,STATE)


def read():
    if not STATE.is_file():
        return None
    return json.loads(win32crypt.CryptUnprotectData(STATE.read_bytes(),None,None,None,1)[1])


def identity(host):
    from datetime import datetime,timezone,timedelta
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives import hashes
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME,'PATRIK trusted phone')])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(days=92))
            .sign(key,hashes.SHA256()))
    password = secrets.token_urlsafe(32)
    pem = cert.public_bytes(serialization.Encoding.PEM)+key.private_bytes(
        serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(password.encode()))
    return dict(host=host, pem=pem.decode(), password=password,
                pin=base64.b64encode(cert.fingerprint(hashes.SHA256())).decode())


def tls(record):
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version=ssl.TLSVersion.TLSv1_2
    with tempfile.TemporaryDirectory() as tmp:
        pem=Path(tmp)/'cert.pem'
        pem.write_text(record['pem'],encoding='ascii')
        ctx.load_cert_chain(str(pem),password=record['password'])
    return ctx


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Trusted(link.Session):
    def __init__(self,record):
        self.record=record
        self.ip=record['host']
        self.ctx=tls(record)
        self.pin=record['pin']
        self.closed=False
        self.lock=threading.RLock()
        self.key=''
        self.sequence=0
        self.recent=[]
        self.modern=True
        self.code='' if 'device' in record else f'{secrets.randbelow(100000000):08d}'
        self.deadline=time.monotonic()+180
        self.attempts=0
        self.until=0
        self.last_seen=0
        self.end=float('inf')
        self.log=lambda msg:None

    def check(self):
        if self.closed or emergency_stop.is_active() or time.time()>=self.record.get('expires',float('inf')):
            raise PermissionError

    def grant(self):
        self.key=secrets.token_urlsafe(32)
        self.until=time.time()+8*3600
        self.sequence=0
        self.last_seen=time.time()
        return {'key':self.key,'expires':int(self.until)}

    def call(self,d,auth,addr):
        self.check()
        if not isinstance(d,dict) or len(auth)>128:raise PermissionError
        cmd=d['cmd']
        if cmd=='enroll':
            with self.lock:
                if not self.code or time.monotonic()>=self.deadline or self.attempts>=5:
                    raise PermissionError
                self.attempts+=1
                if d.get('idToken'):
                    client=SecretStore.get('google_web_id')
                    owner=SecretStore.get('google_owner')
                    if not client or not owner or _verify(d['idToken'],client,None)!=owner:
                        raise PermissionError
                elif not hmac.compare_digest(self.code,auth):
                    raise PermissionError
                self.check()
                if time.monotonic()>=self.deadline: raise PermissionError
                token=secrets.token_urlsafe(32)
                record=dict(self.record,device=digest(token),expires=time.time()+LIFETIME)
                save(record)
                self.record=record
                self.code=''
                log_audit('phone','enrolled','ok',{})
                return dict(self.grant(),device=token)
        if cmd=='resume':
            with self.lock:
                if not auth or not hmac.compare_digest(self.record.get('device',''),digest(auth)):
                    raise PermissionError
                if abs(time.time()-d.get('ts',0))>20 or d.get('seq',0)<=self.record.get('resume',0):
                    raise PermissionError
                self.record['resume']=d['seq']
                save(self.record)
                self.check()
                return self.grant()
        if not self.key or not hmac.compare_digest(self.key,auth) or time.time()>=self.until:
            raise PermissionError
        if cmd=='disconnect':
            self.validate_request(d)
            with self.lock:
                self.key=''
                self.last_seen=0
            return {'text':'Session locked'}
        if cmd not in ALLOWED:raise PermissionError
        self.last_seen=time.time()
        result=super().call(d,auth,addr)
        self.check()
        if cmd not in ('frame','move','status'):
            log_audit('phone',cmd,'completed',{})
        return result


class Bridge:
    def __init__(self):
        self.server=None
        self.lock=threading.RLock()
        self.stop_event=threading.Event()
        self.worker=None

    def close(self):
        with self.lock:
            if self.server:
                s=self.server.session
                with s.lock:
                    s.closed=True
                    s.key=''
                    s.code=''
                self.server.shutdown()
                self.server.server_close()
                self.server=None

    def open(self,record):
        s=Trusted(record)
        server=link.Server((s.ip,PORT),link.Handler)
        server.session=s
        self.server=server
        threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.2},daemon=True).start()
        return s

    def maintain(self):
        while not self.stop_event.is_set():
            try:
                with self.lock:
                    if self.server:
                        s=self.server.session
                        if (s.ip not in link.addresses() or (s.code and time.monotonic()>=s.deadline)
                            or s.record.get('expires',float('inf'))<=time.time()):
                            self.close()
                    elif STATE.exists() and not emergency_stop.is_active():
                        record=read()
                        if record['expires']>time.time() and record['host'] in link.addresses():
                            self.open(record)
            except Exception as exc:
                logger.warning('Trusted phone offline: %s',type(exc).__name__)
            self.stop_event.wait(10)

    def start(self):
        self.stop_event.clear()
        self.worker=threading.Thread(target=self.maintain,daemon=True)
        self.worker.start()

    def shutdown(self):
        self.stop_event.set()
        self.close()

    def status(self):
        with self.lock:
            s=self.server.session if self.server else None
            record=s.record if s else (read() or {})
            return dict(addresses=link.addresses(),host=record.get('host'),trusted='device' in record,
                        expires=record.get('expires'),listening=bool(s),active=bool(s and s.last_seen>time.time()-20),
                        stopped=emergency_stop.is_active())


bridge=Bridge()


def routes(require_auth):
    router=APIRouter(prefix='/api/v2/phone',tags=['Trusted phone'])

    @router.get('/status')
    def status(request:Request):
        require_auth(request,check_csrf=False)
        return bridge.status()

    @router.post('/enable')
    def enable(request:Request,body:dict):
        require_auth(request)
        with bridge.lock:
            if emergency_stop.is_active() or body.get('host') not in link.addresses():
                raise HTTPException(400,'Choose an available private network and check emergency stop.')
            if STATE.exists():
                raise HTTPException(409,'Revoke the previous device before replacing it.')
            bridge.close()
            try:
                s=bridge.open(identity(body['host']))
            except OSError:
                raise HTTPException(409,'Cannot start private listener. Check this network and port 8780.')
            return dict(host=s.ip,code=s.code,fingerprint=base64.b64decode(s.pin).hex()[:12].upper())

    @router.post('/revoke')
    def revoke(request:Request):
        require_auth(request)
        with bridge.lock:
            bridge.close()
            STATE.unlink(missing_ok=True)
            log_audit('phone','revoked','ok',{})
        return {'ok':True}

    return router
