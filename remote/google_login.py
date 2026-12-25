"""Local Google OIDC. Only a linked Google subject may create a session."""
import base64
import hashlib
import secrets
import threading
import time
from urllib.parse import urlencode

import requests
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.id_token import verify_oauth2_token

from config import SecretStore, load_config
from remote.authentication import auth_manager

_pending = {}
_lock = threading.Lock()


def _take(state, cookie):
    with _lock:
        item = _pending.get(state)
        if not item or not secrets.compare_digest(item["cookie"], cookie):
            raise ValueError("Invalid sign-in session")
        del _pending[state]
    if time.monotonic() >= item["until"]:
        raise ValueError("Sign-in expired")
    return item


def _verify(token, client, nonce):
    def fetch(*args, **kwargs):
        kwargs["timeout"] = 8
        return GoogleRequest()(*args, **kwargs)
    claims = verify_oauth2_token(token, fetch, audience=client)
    allowed = {client}
    if nonce is None and SecretStore.get("google_android_id"):
        allowed.add(SecretStore.get("google_android_id"))
    if (not claims.get("sub") or claims.get("email_verified") is not True
            or claims.get("nonce") != nonce or claims.get("azp", client) not in allowed):
        raise ValueError("Google identity could not be verified")
    return claims["sub"]


def routes(require_auth, verify_password):
    router = APIRouter(prefix="/api/v2/auth/google", tags=["Google sign-in"])

    def local(request, post=False):
        host = f"localhost:{load_config().port}"
        origin = "http://" + host
        if (request.client.host not in ("127.0.0.1","::1","testclient")
                or request.headers.get("host") != host
                or (post and request.headers.get("origin") != origin)):
            raise HTTPException(403, "Use " + origin + " for Google sign-in.")
        return origin + "/api/v2/auth/google/callback"

    @router.get("/status")
    def status(request: Request):
        local(request)
        return {"configured": bool(SecretStore.get("google_web_id") and SecretStore.get("google_web_secret")),
                "linked": bool(SecretStore.get("google_owner"))}

    @router.post("/begin")
    def begin(request: Request, body: dict):
        redirect = local(request, True)
        action = body.get("action")
        if action not in ("link","login","unlink"):
            raise HTTPException(400, "Unknown action")
        sid = None
        if action != "login":
            require_auth(request)
            verify_password(str(body.get("password","")),request)
            sid = request.cookies.get("patrik_sid")
        if action == "unlink":
            if not SecretStore.delete("google_owner"):
                raise HTTPException(409,"Could not unlink Google")
            return {"ok":True}
        client = SecretStore.get("google_web_id")
        if not client or not SecretStore.get("google_web_secret"):
            raise HTTPException(503, "Set up Google OAuth on Windows first")
        if bool(SecretStore.get("google_owner")) != (action == "login"):
            raise HTTPException(409, "Check account linking in Security")
        state, nonce, cookie, verifier = [secrets.token_urlsafe(40) for _ in range(4)]
        with _lock:
            now = time.monotonic()
            for key in list(_pending):
                if _pending[key]["until"] <= now:
                    del _pending[key]
            if len(_pending) >= 20:
                raise HTTPException(429, "Try again later")
            _pending[state] = dict(until=now+300, nonce=nonce, cookie=cookie, verifier=verifier, sid=sid)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(dict(
            client_id=client, redirect_uri=redirect, response_type="code", scope="openid email",
            state=state, nonce=nonce, prompt="select_account", code_challenge=challenge, code_challenge_method="S256"))
        response = JSONResponse({"url":url},headers={"Cache-Control":"no-store"})
        response.set_cookie("patrik_google",cookie,max_age=300,httponly=True,samesite="lax",
                            path="/api/v2/auth/google/callback")
        return response

    @router.get("/callback")
    def callback(request: Request, state: str="", code: str=""):
        uri = local(request)
        headers = {"Referrer-Policy":"no-referrer","Cache-Control":"no-store"}
        try:
            item = _take(state,request.cookies.get("patrik_google",""))
            if not code:
                raise ValueError()
            client = SecretStore.get("google_web_id")
            if not client:
                raise ValueError()
            r = requests.post("https://oauth2.googleapis.com/token",data=dict(
                code=code,client_id=client,client_secret=SecretStore.get("google_web_secret"),
                redirect_uri=uri,code_verifier=item["verifier"],grant_type="authorization_code"),
                allow_redirects=False,timeout=10)
            r.raise_for_status()
            sub = _verify(r.json()["id_token"],client,item["nonce"])
            response = RedirectResponse("/",status_code=303,headers=headers)
            if item["sid"]:
                if request.cookies.get("patrik_sid") != item["sid"] or not auth_manager.validate_session(item["sid"]):
                    raise ValueError()
                with _lock:
                    if SecretStore.get("google_owner") or not SecretStore.set("google_owner",sub):
                        raise ValueError()
            else:
                if sub != SecretStore.get("google_owner"):
                    raise ValueError()
                sess = auth_manager._create_session(request.client.host,"Google","google")["session"]
                response.set_cookie("patrik_sid",sess["sid"],httponly=True,samesite="lax",
                                    max_age=load_config().session_ttl_minutes*60)
            response.delete_cookie("patrik_google",path="/api/v2/auth/google/callback")
            return response
        except Exception:
            return RedirectResponse("/login?google=failed",status_code=303,headers=headers)
    return router
