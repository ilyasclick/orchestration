"""Google OIDC browser entry for Maestro; legacy MCP confirmation remains separate."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
import time
from urllib.parse import urlencode
from urllib.request import Request as URLRequest, build_opener, HTTPRedirectHandler
from urllib.error import URLError

import jwt
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from .store import Principal, authorize
from .voice_auth import AttemptStore, ATTEMPT, TARGET, TENANT, TOKEN, STRINGS, TTL_SECONDS, resolve_language
from .voice_link import COOKIE, PREFIX, NEKO_PATH, HEADERS
from .neko_prepare import launch_neko_auth

PATH = "/voice/oauth/"
CALLBACK = PATH + "callback"
OAUTH_COOKIE = "__Secure-maestro-oauth"
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_KEYS = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")


def token():
    return secrets.token_urlsafe(32)


def valid_token(value):
    return isinstance(value, str) and TOKEN.fullmatch(value) is not None


def equal(a, b):
    return isinstance(a, str) and isinstance(b, str) and secrets.compare_digest(a, b)


class OAuthAttemptStore(AttemptStore):
    """Use additive SQLite tables and an atomic one-use state machine."""
    def __init__(self, path):
        super().__init__(path)
        with self.db() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS browser_oauth (
                    attempt_id TEXT PRIMARY KEY REFERENCES attempts(id),
                    state_hash TEXT UNIQUE,
                    nonce_hash TEXT,
                    verifier TEXT,
                    launch_state TEXT NOT NULL DEFAULT 'NOT_REQUESTED'
                );
            """)
            if "completion_hash" not in {r[1] for r in c.execute("PRAGMA table_info(browser_oauth)")}:
                c.execute("ALTER TABLE browser_oauth ADD COLUMN completion_hash TEXT")

    def close_authorized(self, tenant):
        if not TENANT.fullmatch(tenant):
            return
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("UPDATE browser_oauth SET completion_hash=(SELECT browser_hash FROM attempts WHERE id=browser_oauth.attempt_id) WHERE attempt_id IN (SELECT id FROM attempts WHERE tenant=? AND state='ACTIVE' AND expires>?)",(tenant,time.time()))
            c.execute("UPDATE attempts SET state='AUTHORIZED',browser_hash=NULL,completed=? WHERE tenant=? AND state='ACTIVE' AND id IN (SELECT attempt_id FROM browser_oauth)",(time.time(),tenant))

    def finish(self, attempt_id, state, *, now=None):
        if state != "AUTHORIZED":
            return super().finish(attempt_id,state,now=now)
        now=time.time() if now is None else now
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("UPDATE browser_oauth SET completion_hash=(SELECT browser_hash FROM attempts WHERE id=browser_oauth.attempt_id) WHERE attempt_id=? AND attempt_id IN (SELECT id FROM attempts WHERE state='ACTIVE' AND expires>?)",(attempt_id,now))
            c.execute("UPDATE attempts SET state='AUTHORIZED',browser_hash=NULL,completed=? WHERE id=? AND state IN ('ISSUED','PREPARED','ACTIVE')",(now,attempt_id))

    def completion_receipt(self, attempt, browser):
        if not isinstance(attempt,str) or not ATTEMPT.fullmatch(attempt) or not valid_token(browser):
            return None
        with self.db() as c:
            row=c.execute("SELECT a.tenant,o.completion_hash FROM attempts a JOIN browser_oauth o ON o.attempt_id=a.id WHERE a.id=? AND a.state='AUTHORIZED' AND a.expires>?",(attempt,time.time())).fetchone()
        return row[0] if row and equal(row[1],self.digest(browser)) else None

    def is_oauth_attempt(self, attempt):
        if not isinstance(attempt, str) or not ATTEMPT.fullmatch(attempt):
            return False
        with self.db() as c:
            return c.execute("SELECT 1 FROM browser_oauth WHERE attempt_id=?", (attempt,)).fetchone() is not None

    def prepare_link(self, attempt_id, value, *, now=None):
        # A browser OAuth link must never enter the legacy confirmation path.
        if self.is_oauth_attempt(attempt_id):
            return None
        return super().prepare_link(attempt_id, value, now=now)

    def create_oauth(self, tenant, language, target_id, *, now=None):
        if not TENANT.fullmatch(tenant) or language not in STRINGS or not TARGET.fullmatch(target_id):
            raise ValueError("Invalid attempt identity")
        now = time.time() if now is None else now
        attempt, secret = secrets.token_hex(16), token()
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("UPDATE attempts SET state='EXPIRED',browser_hash=NULL,completed=? WHERE tenant=? AND expires<=? AND state IN ('ISSUED','PREPARED','ACTIVE','OAUTH_PENDING','OAUTH_EXCHANGING')", (now,tenant,now))
            c.execute("UPDATE browser_oauth SET verifier=NULL,nonce_hash=NULL WHERE attempt_id IN (SELECT id FROM attempts WHERE tenant=? AND state='EXPIRED')", (tenant,))
            if c.execute("SELECT 1 FROM attempts WHERE tenant=? AND expires>? AND state IN ('PREPARED','ACTIVE','OAUTH_PENDING','OAUTH_EXCHANGING')", (tenant,now)).fetchone():
                return None
            c.execute("UPDATE attempts SET state='SUPERSEDED',browser_hash=NULL,completed=? WHERE tenant=? AND state='ISSUED'",(now,tenant))
            c.execute("INSERT INTO attempts(id,tenant,token_hash,language,state,created,expires) VALUES(?,?,?,?,?,?,?)",
                      (attempt,tenant,self.digest(secret),language,"ISSUED",now,now+TTL_SECONDS))
            c.execute("INSERT INTO link_bindings(attempt_id,target_id) VALUES(?,?)",(attempt,target_id))
            c.execute("INSERT INTO browser_oauth(attempt_id) VALUES(?)",(attempt,))
        return {"id":attempt,"token":secret,"expires_at":now+TTL_SECONDS}

    def start_oauth(self, attempt, secret, *, now=None):
        if not isinstance(attempt,str) or not ATTEMPT.fullmatch(attempt) or not valid_token(secret):
            return None
        now = time.time() if now is None else now
        state, nonce, verifier, browser = token(), token(), token(), token()
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT a.token_hash,a.state,a.expires FROM attempts a JOIN browser_oauth o ON o.attempt_id=a.id WHERE a.id=?", (attempt,)).fetchone()
            if not row or row[1]!="ISSUED" or row[2]<=now or not equal(row[0],self.digest(secret)):
                return None
            c.execute("UPDATE attempts SET state='OAUTH_PENDING',browser_hash=? WHERE id=?",(self.digest(browser),attempt))
            c.execute("UPDATE browser_oauth SET state_hash=?,nonce_hash=?,verifier=? WHERE attempt_id=?",
                      (self.digest(state),self.digest(nonce),verifier,attempt))
        return {"state":state,"nonce":nonce,"verifier":verifier,"browser":browser,"expires":row[2]}

    def take_callback(self, state, browser, *, now=None):
        if not valid_token(state) or not valid_token(browser):
            return None
        now = time.time() if now is None else now
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT a.id,a.tenant,a.expires,a.browser_hash,b.target_id,o.nonce_hash,o.verifier FROM attempts a JOIN browser_oauth o ON o.attempt_id=a.id JOIN link_bindings b ON b.attempt_id=a.id WHERE o.state_hash=? AND a.state='OAUTH_PENDING' AND a.expires>?",(self.digest(state),now)).fetchone()
            if not row or not equal(row[3],self.digest(browser)) or not valid_token(row[6]):
                return None
            c.execute("UPDATE attempts SET state='OAUTH_EXCHANGING',browser_hash=NULL WHERE id=?",(row[0],))
            c.execute("UPDATE browser_oauth SET verifier=NULL WHERE attempt_id=?",(row[0],))
        return dict(zip(("attempt","tenant","expires","_browser_hash","target_id","nonce_hash","verifier"),row))

    def fail_callback(self, attempt, *, now=None):
        now = time.time() if now is None else now
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("UPDATE attempts SET state='FAILED',browser_hash=NULL,completed=? WHERE id=? AND state='OAUTH_EXCHANGING'",(now,attempt))
            c.execute("UPDATE browser_oauth SET verifier=NULL,nonce_hash=NULL WHERE attempt_id=?",(attempt,))

    def activate_oauth(self, claim, tenant, target_id, *, now=None):
        now = time.time() if now is None else now
        if not equal(claim["tenant"],tenant) or not equal(claim["target_id"],target_id):
            return None
        browser=token()
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT a.tenant,a.expires,b.target_id FROM attempts a JOIN browser_oauth o ON o.attempt_id=a.id JOIN link_bindings b ON b.attempt_id=a.id WHERE a.id=? AND a.state='OAUTH_EXCHANGING' AND a.expires>?",(claim["attempt"],now)).fetchone()
            if not row or not equal(row[0],tenant) or not equal(row[2],target_id):
                return None
            c.execute("UPDATE attempts SET state='ACTIVE',browser_hash=? WHERE id=?",(self.digest(browser),claim["attempt"]))
            c.execute("UPDATE browser_oauth SET nonce_hash=NULL,verifier=NULL WHERE attempt_id=?",(claim["attempt"],))
        return browser

    def verify_only(self, claim, tenant, target_id, *, now=None):
        """Complete a Google-only canary without granting any Neko session."""
        now = time.time() if now is None else now
        if not equal(claim["tenant"],tenant) or not equal(claim["target_id"],target_id):
            return False
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT a.tenant,a.expires,b.target_id FROM attempts a JOIN browser_oauth o ON o.attempt_id=a.id JOIN link_bindings b ON b.attempt_id=a.id WHERE a.id=? AND a.state='OAUTH_EXCHANGING' AND a.expires>?",(claim["attempt"],now)).fetchone()
            if not row or not equal(row[0],tenant) or not equal(row[2],target_id):
                return False
            c.execute("UPDATE attempts SET state='OAUTH_VERIFIED',browser_hash=NULL,completed=? WHERE id=?",(now,claim["attempt"]))
            c.execute("UPDATE browser_oauth SET nonce_hash=NULL,verifier=NULL WHERE attempt_id=?",(claim["attempt"],))
            return True

    def launch_binding(self, attempt, browser, *, now=None):
        if not self.is_oauth_attempt(attempt):
            return None
        return super().validate_link(attempt,browser,now=now)

    def claim_launch(self, attempt, browser, *, now=None):
        if not valid_token(browser) or not self.is_oauth_attempt(attempt):
            return "DENIED"
        now=time.time() if now is None else now
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT o.launch_state,a.browser_hash FROM browser_oauth o JOIN attempts a ON a.id=o.attempt_id WHERE a.id=? AND a.state='ACTIVE' AND a.expires>?",(attempt,now)).fetchone()
            if not row or not equal(row[1],self.digest(browser)):
                return "DENIED"
            if row[0]!="NOT_REQUESTED":
                return row[0]
            c.execute("UPDATE browser_oauth SET launch_state='REQUESTED' WHERE attempt_id=?",(attempt,))
            return "NEW"

    def finish_launch(self, attempt, success):
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("UPDATE browser_oauth SET launch_state=? WHERE attempt_id=? AND launch_state='REQUESTED'",("READY" if success else "FAILED",attempt))

    def validate_link(self, attempt_id, browser_session, *, now=None):
        binding=super().validate_link(attempt_id,browser_session,now=now)
        if not binding:
            return None
        with self.db() as c:
            row=c.execute("SELECT launch_state FROM browser_oauth WHERE attempt_id=?",(attempt_id,)).fetchone()
        return binding if not row or row[0]=="READY" else None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def google_json(url, body=None):
    """Only fixed HTTPS Google endpoints; never persist or log response bodies."""
    if url not in (GOOGLE_TOKEN,GOOGLE_KEYS):
        raise ValueError("Unexpected Google endpoint")
    req=URLRequest(url,data=urlencode(body).encode("ascii") if body is not None else None,
                   headers={"Accept":"application/json","Content-Type":"application/x-www-form-urlencoded"})
    with build_opener(NoRedirect()).open(req,timeout=10) as r:
        raw=r.read(262145)
    if len(raw)>262144:
        raise ValueError("Google response too large")
    result=json.loads(raw)
    if not isinstance(result,dict):
        raise ValueError("Invalid Google response")
    return result


class GoogleOIDC:
    def __init__(self, client_id, client_secret, redirect_uri, policy, *, fetch=google_json):
        self.client_id=client_id
        self.client_secret=client_secret
        self.redirect_uri=redirect_uri
        self.policy=policy
        self.fetch=fetch

    def authorization_url(self, flow):
        challenge=base64.urlsafe_b64encode(hashlib.sha256(flow["verifier"].encode("ascii")).digest()).rstrip(b"=").decode("ascii")
        return GOOGLE_AUTH+"?"+urlencode({"client_id":self.client_id,"redirect_uri":self.redirect_uri,
            "response_type":"code","scope":"openid email","state":flow["state"],"nonce":flow["nonce"],
            "code_challenge":challenge,"code_challenge_method":"S256","prompt":"select_account","access_type":"online"})

    def exchange(self, code, claim):
        if not isinstance(code,str) or not 1<=len(code)<=4096 or any(ord(x)<32 or ord(x)>126 for x in code):
            raise ValueError("Invalid authorization code")
        result=self.fetch(GOOGLE_TOKEN,{"client_id":self.client_id,"client_secret":self.client_secret,
            "code":code,"code_verifier":claim["verifier"],"grant_type":"authorization_code","redirect_uri":self.redirect_uri})
        raw=result.get("id_token")
        if not isinstance(raw,str) or not 1<=len(raw)<=32768:
            raise ValueError("Missing ID token")
        header=jwt.get_unverified_header(raw)
        kid=header.get("kid")
        if header.get("alg")!="RS256" or not isinstance(kid,str) or not 1<=len(kid)<=128:
            raise ValueError("Unsupported signature")
        keys=self.fetch(GOOGLE_KEYS).get("keys")
        if not isinstance(keys,list):
            raise ValueError("Missing Google keys")
        matches=[k for k in keys if isinstance(k,dict) and k.get("kid")==kid and k.get("kty")=="RSA" and k.get("alg","RS256")=="RS256" and k.get("use","sig")=="sig"]
        if len(matches)!=1:
            raise ValueError("Unknown signing key")
        claims=jwt.decode(raw,jwt.PyJWK.from_dict(matches[0]).key,algorithms=["RS256"],audience=self.client_id,
            issuer=ISSUERS,options={"require":["exp","iat","iss","aud","sub","nonce","email","email_verified"],"strict_aud":True})
        if claims.get("azp",self.client_id)!=self.client_id or claims.get("email_verified") is not True:
            raise ValueError("Invalid authorized party")
        if not isinstance(claims["nonce"],str) or not valid_token(claims["nonce"]) or not equal(AttemptStore.digest(claims["nonce"]),claim["nonce_hash"]):
            raise ValueError("Nonce mismatch")
        if not isinstance(claims["sub"],str) or not 1<=len(claims["sub"])<=255 or not isinstance(claims["email"],str):
            raise ValueError("Invalid subject")
        return authorize(Principal(claims["sub"],claims["email"],float(claims["exp"]),claims["aud"],True),self.policy())


class OAuthLinks:
    def __init__(self, legacy, oidc, *, launch=launch_neko_auth, verify_only=False, native_tenants=frozenset(), native_all=False):
        self.legacy=legacy
        self.attempts=legacy.attempts
        self.oidc=oidc
        self.launch=launch
        self.verify_only=verify_only
        self.native_tenants=frozenset(native_tenants)
        self.native_all=bool(native_all)
        self.origin=legacy.origin

    def connect(self, tenant):
        if not self.legacy.enabled(tenant):
            return {"status":"VOICE_DISABLED","chat_authorized":False}
        target=self.legacy.resolver(tenant)
        if not target or target.auth_state not in ("AUTH_REQUIRED","AUTH_EXPIRED") or not self.origin or not self.legacy.backend:
            return {"status":"NEKO_UNAVAILABLE","chat_authorized":False}
        row=self.attempts.create_oauth(tenant,resolve_language(),target.target_id)
        if not row:
            return {"status":"NEKO_AUTH_IN_PROGRESS","chat_authorized":False}
        return {"status":"NEKO_AUTH_REQUIRED","chat_authorized":False,"authorization_mode":"GOOGLE_BROWSER_OIDC",
            "authorization_url":self.origin+PATH+"#"+row["id"]+"."+row["token"],"expires_at":row["expires_at"],"ttl_seconds":TTL_SECONDS}

    def landing(self, request):
        nonce=token()
        page="""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Maestro — Google</title><body><h1>Maestro</h1><p id="msg">Подключение через Google…</p><script nonce="NONCE">
(async()=>{const msg=document.getElementById("msg");const parts=location.hash.slice(1).split(".");
history.replaceState(null,"",location.pathname);
if(parts.length!==2){msg.textContent="Откройте новую ссылку из Maestro.";return;}
try{const r=await fetch("/voice/oauth/prepare",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},body:JSON.stringify({attempt_id:parts[0],token:parts[1]})});
if(!r.ok){msg.textContent="Ссылка недействительна или использована.";return;}
const d=await r.json();location.replace(d.authorization_url);
}catch{msg.textContent="Не удалось начать вход.";}})();
</script></body></html>""".replace("NONCE",nonce)
        return HTMLResponse(page,headers={**HEADERS,"Content-Security-Policy":"default-src 'none'; script-src 'nonce-"+nonce+"'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"})

    async def prepare(self, request):
        if request.headers.get("origin")!=self.origin or request.headers.get("content-type","").split(";")[0]!="application/json":
            return JSONResponse({"status":"LINK_REJECTED"},status_code=403,headers=HEADERS)
        buf=bytearray()
        try:
            async for chunk in request.stream():
                buf.extend(chunk)
                if len(buf)>512:
                    return JSONResponse({"status":"LINK_REJECTED"},status_code=413,headers=HEADERS)
            body=json.loads(buf)
        except (ValueError,TypeError):
            return JSONResponse({"status":"LINK_REJECTED"},status_code=400,headers=HEADERS)
        if not isinstance(body,dict) or set(body)!={"attempt_id","token"}:
            return JSONResponse({"status":"LINK_REJECTED"},status_code=400,headers=HEADERS)
        flow=await asyncio.to_thread(self.attempts.start_oauth,body["attempt_id"],body["token"])
        if not flow:
            return JSONResponse({"status":"LINK_REJECTED"},status_code=404,headers=HEADERS)
        response=JSONResponse({"authorization_url":self.oidc.authorization_url(flow)},headers=HEADERS)
        response.set_cookie(OAUTH_COOKIE,flow["browser"],max_age=max(0,int(flow["expires"]-time.time())),
                            secure=True,httponly=True,samesite="lax",path=PATH)
        return response

    def callback_response(self, result, attempt=None, browser=None, expires=None, *, consume=True):
        # Redirect to a clean same-origin document; no Google code in page or logs.
        response=RedirectResponse(PATH+"complete" if result=="OK" else PATH+"failed",status_code=303,headers=HEADERS)
        if consume:
            response.delete_cookie(OAUTH_COOKIE,path=PATH,secure=True,httponly=True,samesite="lax")
        if result=="OK":
            response.set_cookie(COOKIE,attempt+"."+browser,max_age=max(0,int(expires-time.time())),
                                secure=True,httponly=True,samesite="strict",path=PREFIX)
        return response

    async def callback(self, request):
        params=request.query_params
        states=params.getlist("state")
        if len(states)!=1:
            return self.callback_response("FAILED",consume=False)
        claim=await asyncio.to_thread(self.attempts.take_callback,states[0],request.cookies.get(OAUTH_COOKIE))
        if not claim:
            return self.callback_response("FAILED",consume=False)
        try:
            codes=params.getlist("code")
            if "error" in params or len(codes)!=1:
                raise ValueError("Authorization declined")
            principal=await asyncio.to_thread(self.oidc.exchange,codes[0],claim)
            if not equal(principal.tenant,claim["tenant"]) or not self.legacy.enabled(principal.tenant):
                raise ValueError("Account mismatch")
            target=await asyncio.to_thread(self.legacy.resolver,principal.tenant)
            if not target or target.auth_state not in ("AUTH_REQUIRED","AUTH_EXPIRED") or not equal(target.target_id,claim["target_id"]):
                raise ValueError("Target changed")
            if self.verify_only:
                ok=await asyncio.to_thread(self.attempts.verify_only,claim,principal.tenant,target.target_id)
                if not ok:
                    raise ValueError("Attempt expired")
                nonce=token()
                page=HTMLResponse("""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Maestro — Google</title><p>Google OAuth: аккаунт подтверждён. Это проверка Google, Neko не запускался.</p><script nonce="NONCE">history.replaceState(null,"","/voice/oauth/");</script></html>""".replace("NONCE",nonce),headers={**HEADERS,"Content-Security-Policy":"default-src 'none'; script-src 'nonce-"+nonce+"'; base-uri 'none'; frame-ancestors 'none'"})
                page.delete_cookie(OAUTH_COOKIE,path=PATH,secure=True,httponly=True,samesite="lax")
                return page
            browser=await asyncio.to_thread(self.attempts.activate_oauth,claim,principal.tenant,target.target_id)
            if not browser:
                raise ValueError("Attempt expired")
            return self.callback_response("OK",claim["attempt"],browser,claim["expires"])
        except Exception:
            # Do not log provider payloads, codes, claims, or exception messages.
            await asyncio.to_thread(self.attempts.fail_callback,claim["attempt"])
            return self.callback_response("FAILED")

    def complete(self, request):
        nonce=token()
        page="""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Maestro — Neko</title><body><p>Открываем персональный Neko…</p><a href="/voice/oauth/entry">Открыть Neko</a><script nonce="NONCE">location.replace("/voice/oauth/entry");</script></body></html>""".replace("NONCE",nonce)
        return HTMLResponse(page,headers={**HEADERS,"Content-Security-Policy":"default-src 'none'; script-src 'nonce-"+nonce+"'; base-uri 'none'; frame-ancestors 'none'"})

    async def result(self, request):
        # A completion receipt proves only the result of this exact browser attempt.
        # It is never accepted by the gateway or used to launch a browser.
        cookie=request.cookies.get(COOKIE,"").split(".")
        state="SESSION_CLOSED"
        if len(cookie)==2:
            attempt,browser=cookie
            tenant=await asyncio.to_thread(self.attempts.completion_receipt,attempt,browser)
            if tenant and self.legacy.enabled(tenant):
                state="AUTHORIZED_LOCAL"
            else:
                binding=await asyncio.to_thread(self.attempts.launch_binding,attempt,browser)
                if binding and self.legacy.enabled(binding["tenant"]):
                    target=await asyncio.to_thread(self.legacy.resolver,binding["tenant"])
                    if target and equal(target.target_id,binding["target_id"]):
                        if target.auth_state=="AUTHORIZED_LOCAL":
                            await asyncio.to_thread(self.attempts.finish,attempt,"AUTHORIZED")
                            state="AUTHORIZED_LOCAL"
                        elif target.auth_state in ("AUTH_REQUIRED","AUTH_EXPIRED"):
                            state="PENDING"
                    if state=="SESSION_CLOSED":
                        tenant=await asyncio.to_thread(self.attempts.completion_receipt,attempt,browser)
                        state="AUTHORIZED_LOCAL" if tenant and self.legacy.enabled(tenant) else "CHECK_PENDING"
                else:
                    tenant=await asyncio.to_thread(self.attempts.completion_receipt,attempt,browser)
                    if tenant and self.legacy.enabled(tenant):
                        state="AUTHORIZED_LOCAL"
        if request.query_params.get("result")=="1":
            return JSONResponse({"status":state},headers=HEADERS)
        messages={
            "AUTHORIZED_LOCAL":"Авторизация CWA успешно сохранена. Можно закрыть эту страницу и вернуться в Maestro.",
            "SESSION_CLOSED":"Сессия закрыта или истекла. Проверьте статус в Maestro.",
            "PENDING":"Авторизация ещё не завершена. Вернитесь в окно входа.",
            "CHECK_PENDING":"Статус пока не подтверждён. Проверьте его в Maestro."
        }
        page=HTMLResponse('<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Maestro</title><body><h1>Maestro</h1><p>'+messages[state]+'</p></body></html>',headers={**HEADERS,"Content-Security-Policy":"default-src 'none'; frame-ancestors 'none'; base-uri 'none'"})
        return page

    async def entry(self, request):
        if self.verify_only:
            return Response("Google-only verification; Neko launch disabled.",status_code=403,headers=HEADERS)
        if request.method!="GET" or request.headers.get("sec-fetch-site") not in (None,"same-origin","none") or any("prefetch" in request.headers.get(k,"").lower() for k in ("purpose","sec-purpose")):
            return Response("Neko access denied.",status_code=403,headers=HEADERS)
        if request.query_params.get("result") in ("1","page"):
            return await self.result(request)
        cookie=request.cookies.get(COOKIE,"").split(".")
        if len(cookie)!=2:
            return Response("Neko access denied.",status_code=403,headers=HEADERS)
        attempt,browser=cookie
        binding=await asyncio.to_thread(self.attempts.launch_binding,attempt,browser)
        if not binding or not self.legacy.enabled(binding["tenant"]):
            return Response("Neko access denied.",status_code=403,headers=HEADERS)
        target=await asyncio.to_thread(self.legacy.resolver,binding["tenant"])
        if not target or target.target_id!=binding["target_id"]:
            return Response("Neko access denied.",status_code=403,headers=HEADERS)
        if target.auth_state=="AUTHORIZED_LOCAL":
            await asyncio.to_thread(self.attempts.finish,attempt,"AUTHORIZED")
            r=HTMLResponse('<!doctype html><html lang="ru"><meta charset="utf-8"><title>Maestro</title><h1>Maestro</h1><p>Авторизация CWA успешно сохранена. Можно вернуться в Maestro.</p></html>',headers=HEADERS)
            r.delete_cookie(COOKIE,path=PREFIX,secure=True,httponly=True,samesite="strict")
            return r
        if target.auth_state not in ("AUTH_REQUIRED","AUTH_EXPIRED"):
            return Response("Neko access denied.",status_code=403,headers=HEADERS)
        phase=await asyncio.to_thread(self.attempts.claim_launch,attempt,browser)
        if phase=="NEW":
            status=await asyncio.to_thread(self.launch,binding["tenant"],attempt)
            success=status=="LAUNCH_STARTED"
            await asyncio.to_thread(self.attempts.finish_launch,attempt,success)
            if not success:
                if status=="ALREADY_AUTHORIZED":
                    await asyncio.to_thread(self.attempts.finish,attempt,"AUTHORIZED")
                else:
                    await asyncio.to_thread(self.attempts.finish,attempt,"FAILED")
                return JSONResponse({"status":status},status_code=200 if status=="ALREADY_AUTHORIZED" else 503,headers=HEADERS)
        elif phase!="READY":
            return JSONResponse({"status":"LAUNCH_ALREADY_REQUESTED" if phase=="REQUESTED" else "LAUNCH_REJECTED"},status_code=409,headers=HEADERS)
        current=await asyncio.to_thread(self.legacy.browser_binding,attempt+"."+browser)
        if current!=binding:
            return Response("Neko access denied.",status_code=403,headers=HEADERS)
        destination=NEKO_PATH+"api/oauth/login" if self.native_all or binding["tenant"] in self.native_tenants else NEKO_PATH
        return RedirectResponse(destination,status_code=303,headers=HEADERS)

    def register_routes(self,mcp):
        mcp.custom_route(PATH,methods=["GET"],include_in_schema=False)(self.landing)
        mcp.custom_route(PATH+"prepare",methods=["POST"],include_in_schema=False)(self.prepare)
        mcp.custom_route(CALLBACK,methods=["GET"],include_in_schema=False)(self.callback)
        mcp.custom_route(PATH+"complete",methods=["GET"],include_in_schema=False)(self.complete)
        mcp.custom_route(PATH+"entry",methods=["GET"],include_in_schema=False)(self.entry)
        @mcp.custom_route(PATH+"failed",methods=["GET"],include_in_schema=False)
        async def failed(request:Request):
            return Response("Вход не подтверждён. Ссылка могла быть уже использована. Проверьте статус в Maestro.",status_code=403,media_type="text/plain",headers=HEADERS)
