"""One-use Maestro browser entry; no ChatGPT credentials or transport operations."""
from __future__ import annotations

import asyncio
import json
import os
import secrets
import stat
import time
from dataclasses import dataclass
from http.cookies import SimpleCookie, CookieError
from pathlib import Path
from urllib.parse import urlsplit

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from .voice_auth import AttemptStore, ATTEMPT, TARGET, TENANT, TOKEN, TTL_SECONDS, resolve_language
from .neko_prepare import launch_neko_auth

COOKIE = "__Secure-maestro-neko"
PREFIX = "/voice/"
AUTH_PATH = PREFIX + "auth/"
NEKO_PATH = PREFIX + "neko/"
HEADERS = {"Cache-Control":"no-store", "Referrer-Policy":"no-referrer",
           "X-Content-Type-Options":"nosniff", "X-Frame-Options":"DENY",
           "X-Robots-Tag":"noindex, nofollow"}

@dataclass(frozen=True)
class Target:
    target_id: str
    auth_state: str

class TrustedTargets:
    """Read only a root-maintained mapping, never a browser profile or auth file."""
    def __init__(self, path: Path):
        self.path = Path(path)

    def __call__(self, tenant: str) -> Target | None:
        if not TENANT.fullmatch(tenant):
            return None
        try:
            if not self.path.is_absolute():
                return None
            for parent in self.path.parents:
                st = parent.stat(follow_symlinks=False)
                if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
                    return None
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "r", encoding="utf-8") as f:
                st = os.fstat(f.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022 or st.st_size > 65536:
                    return None
                data = json.loads(f.read(65537))
            if not isinstance(data, dict):
                return None
            seen = set()
            targets = {}
            for key, row in data.items():
                if not TENANT.fullmatch(key) or not isinstance(row, dict) or set(row) != {"target_id","auth_state"}:
                    return None
                target_id, state = row["target_id"], row["auth_state"]
                if not isinstance(target_id,str) or not TARGET.fullmatch(target_id) or target_id in seen:
                    return None
                if state not in ("AUTH_REQUIRED","AUTH_EXPIRED","AUTHORIZED_LOCAL","UNAVAILABLE"):
                    return None
                seen.add(target_id)
                targets[key] = Target(target_id,state)
            return targets.get(tenant)
        except (OSError,ValueError,TypeError):
            return None

class LinkService:
    def __init__(self, attempts: AttemptStore, resolver, enabled, origin: str, backend=None, *, clock=None):
        self.attempts = attempts
        self.resolver = resolver
        self.enabled = enabled
        self.backend = backend
        self.clock = clock
        u = urlsplit(origin)
        self.origin = origin if u.scheme == "https" and u.hostname and not u.username and not u.password and not u.path and not u.query and not u.fragment else None

    def now(self):
        return self.clock() if self.clock else None

    def connect(self, tenant: str, confirmation_code=None, language=None, locale=None) -> dict:
        if not self.enabled(tenant):
            return {"status":"VOICE_DISABLED","chat_authorized":False}
        target = self.resolver(tenant)
        if not target:
            return {"status":"NEKO_NOT_PROVISIONED","chat_authorized":False}
        if not self.origin or not self.backend:
            return {"status":"NEKO_GATEWAY_UNAVAILABLE","chat_authorized":False}
        if target.auth_state == "AUTHORIZED_LOCAL":
            return {"status":"AUTH_ALREADY_PRESENT","chat_authorized":False,"message":"Chat transport is not enabled by this feature."}
        if target.auth_state not in ("AUTH_REQUIRED","AUTH_EXPIRED"):
            return {"status":"NEKO_UNAVAILABLE","chat_authorized":False}
        if confirmation_code is not None:
            ok = self.attempts.confirm_link(tenant,confirmation_code,target.target_id,now=self.now())
            return {"status":"NEKO_ENTRY_CONFIRMED" if ok else "NEKO_CONFIRMATION_REJECTED","chat_authorized":False}
        lang = resolve_language(selected=language,locale=locale)
        a = self.attempts.create(tenant,lang,now=self.now(),target_id=target.target_id)
        return {"status":"NEKO_AUTH_REQUIRED","chat_authorized":False,
                "authorization_url":self.origin+AUTH_PATH+"#"+a["id"]+"."+a["token"],
                "expires_at":a["expires_at"],"ttl_seconds":TTL_SECONDS,
                "message":"Откройте ссылку, подтвердите код через voice_connect и продолжите в Neko." if lang=="ru" else "Open the link, confirm the code with voice_connect, then continue to Neko."}

    def browser_binding(self, cookie: str | None):
        if not isinstance(cookie,str):
            return None
        parts = cookie.split(".")
        if len(parts)!=2:
            return None
        binding = self.attempts.validate_link(*parts,now=self.now())
        if not binding or not self.enabled(binding["tenant"]):
            return None
        target = self.resolver(binding["tenant"])
        if target and target.target_id == binding["target_id"] and target.auth_state=="AUTHORIZED_LOCAL":
            if getattr(self.attempts,"is_oauth_attempt",lambda a:False)(parts[0]):
                self.attempts.finish(parts[0],"AUTHORIZED")
            return None
        if not target or target.target_id != binding["target_id"] or target.auth_state not in ("AUTH_REQUIRED","AUTH_EXPIRED"):
            return None
        return binding

    def landing(self, request: Request):
        nonce = secrets.token_urlsafe(24)
        # Keep token out of HTTP request targets and replace the initial history entry.
        page = """<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Maestro Neko</title><body><h1>Maestro Neko</h1><p id="msg">Подготовка ссылки / Preparing link</p>
<code id="code"></code><p><a id="open" href="/voice/auth/entry" hidden>Открыть Neko / Open Neko</a></p>
<script nonce="NONCE">
(async()=>{
 const msg=document.getElementById("msg"), code=document.getElementById("code");
 const fragment=location.hash.slice(1);
 history.replaceState(null,"",location.pathname);
 if(!fragment){msg.textContent="Откройте новую ссылку из Maestro / Open a new link from Maestro";return;}
 const parts=fragment.split(".");
 if(parts.length!==2){msg.textContent="Недействительная ссылка / Invalid link";return;}
 try{
 const r=await fetch("/voice/auth/prepare",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},body:JSON.stringify({attempt_id:parts[0],token:parts[1]})});
 if(!r.ok){msg.textContent="Ссылка недействительна или уже использована / Link invalid or already used";return;}
 const d=await r.json();code.textContent=d.confirmation_code;
 msg.textContent="Передайте этот код в исходном авторизованном чате Maestro (voice_connect), затем нажмите ссылку ниже. / Confirm this code in your original authenticated Maestro chat, then continue.";
 document.getElementById("open").hidden=false;
 }catch{msg.textContent="Не удалось открыть ссылку / Could not open link";}
})();
</script></body></html>""".replace("NONCE",nonce)
        return HTMLResponse(page,headers={**HEADERS,"Content-Security-Policy":"default-src 'none'; script-src 'nonce-"+nonce+"'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"})

    async def prepare(self, request: Request):
        if not self.origin or not self.backend or request.headers.get("origin") != self.origin or request.headers.get("content-type","").split(";")[0] != "application/json":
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
        attempt,token=body["attempt_id"],body["token"]
        if not isinstance(attempt,str) or not ATTEMPT.fullmatch(attempt) or not isinstance(token,str) or not TOKEN.fullmatch(token):
            return JSONResponse({"status":"LINK_REJECTED"},status_code=404,headers=HEADERS)
        result=await asyncio.to_thread(self.attempts.prepare_link,attempt,token,now=self.now())
        if not result:
            return JSONResponse({"status":"LINK_REJECTED"},status_code=404,headers=HEADERS)
        r=JSONResponse({"status":"CONFIRMATION_REQUIRED","confirmation_code":result["confirmation_code"]},headers=HEADERS)
        r.set_cookie(COOKIE,attempt+"."+result["browser_session"],max_age=max(0,int(result['expires_at']-(self.now() if self.clock else time.time()))),
                     secure=True,httponly=True,samesite="strict",path=PREFIX)
        return r

    async def entry(self, request: Request):
        # Do not launch a browser for a speculative or cross-site request.
        if (request.method!="GET" or request.headers.get("sec-fetch-site") not in (None,"same-origin","none")
                or any("prefetch" in request.headers.get(k,"").lower()
                       for k in ("purpose","sec-purpose"))):
            return JSONResponse({"status":"LAUNCH_REJECTED"},status_code=403,headers=HEADERS)
        cookie=request.cookies.get(COOKIE)
        binding=await asyncio.to_thread(self.browser_binding,cookie)
        if not binding or not self.backend:
            return Response("Neko access not confirmed or expired.",status_code=403,headers=HEADERS)
        attempt=cookie.split(".",1)[0]
        if not ATTEMPT.fullmatch(attempt) or getattr(self.attempts,"is_oauth_attempt",lambda a:False)(attempt):
            return JSONResponse({"status":"LAUNCH_REJECTED"},status_code=403,headers=HEADERS)
        status=await asyncio.to_thread(launch_neko_auth,binding["tenant"],attempt)
        if status=="ALREADY_AUTHORIZED":
            return JSONResponse({"status":status},headers=HEADERS)
        if status not in {"LAUNCH_STARTED","LAUNCH_ALREADY_RUNNING"}:
            code={"LAUNCH_REJECTED":403,"LAUNCH_ALREADY_REQUESTED":409,
                  "PROVISION_BUSY":503,"LAUNCH_FAILED":502,
                  "LAUNCH_OUTCOME_UNVERIFIED":503}.get(status,503)
            return JSONResponse({"status":status},status_code=code,headers=HEADERS)
        current=await asyncio.to_thread(self.browser_binding,cookie)
        if current!=binding:
            return JSONResponse({"status":"SESSION_NO_LONGER_VALID"},status_code=403,headers=HEADERS)
        return RedirectResponse(NEKO_PATH,status_code=303,headers=HEADERS)

    def register_routes(self,mcp):
        @mcp.custom_route(AUTH_PATH,methods=["GET"],include_in_schema=False)
        async def landing(request:Request):
            return self.landing(request)
        @mcp.custom_route(AUTH_PATH+"prepare",methods=["POST"],include_in_schema=False)
        async def prepare(request:Request):
            return await self.prepare(request)
        @mcp.custom_route(AUTH_PATH+"entry",methods=["GET"],include_in_schema=False)
        async def entry(request:Request):
            return await self.entry(request)

class NekoGate:
    """ASGI dispatch guard; trusted backend receives only the server-bound target.
    The backend must use the existing protected Neko HTTP/WSS transport.
    """
    def __init__(self, app, links:LinkService):
        self.app=app
        self.links=links

    async def __call__(self,scope,receive,send):
        if scope["type"] not in ("http","websocket") or not scope.get("path","").startswith(NEKO_PATH):
            return await self.app(scope,receive,send)
        typ=scope["type"]
        cookie=None
        try:
            for k,v in scope.get("headers",[]):
                if k==b"cookie":
                    parsed=SimpleCookie()
                    parsed.load(v.decode("latin1"))
                    if COOKIE in parsed:
                        cookie=parsed[COOKIE].value
                        break
        except (ValueError,TypeError,CookieError):
            cookie=None
        binding=await asyncio.to_thread(self.links.browser_binding,cookie)
        origin=dict(scope.get("headers",[])).get(b"origin",b"").decode("latin1")
        if not binding or not self.links.backend or (typ=="websocket" and origin!=self.links.origin) or (typ=="http" and scope.get("method") not in ("GET","HEAD") and origin!=self.links.origin):
            if typ=="websocket":
                return await send({"type":"websocket.close","code":1008})
            return await Response("Neko access denied.",status_code=403,headers=HEADERS)(scope,receive,send)
        # Strip the gateway cookie before calling the Neko adapter. The browser
        # can never select a target via path, query, headers or request body.
        clean={**scope,"headers":[(k,v) for k,v in scope.get("headers",[]) if k not in (b"cookie",b"authorization",b"x-maestro-neko-target")],
               "maestro_neko_target":binding["target_id"],
               "maestro_neko_tenant":binding["tenant"],
               "maestro_neko_attempt":cookie.split(".",1)[0],
               "maestro_neko_cookie_headers":[(k,v) for k,v in scope.get("headers",[]) if k==b"cookie"]}
        if typ=="http":
            async def protected_send(message):
                if message["type"]=="http.response.start":
                    protected={k.lower().encode():v.encode() for k,v in HEADERS.items()}
                    message={**message,"headers":[(k,v) for k,v in message.get("headers",[]) if k.lower() not in protected]+list(protected.items())}
                await send(message)
            return await self.links.backend(clean,receive,protected_send)
        if typ!="websocket":
            return
        async def run():
            await self.links.backend(clean,receive,send)
        async def guard():
            while True:
                await asyncio.sleep(2)
                current=await asyncio.to_thread(self.links.browser_binding,cookie)
                if not current or current!=binding:
                    return
        worker=asyncio.create_task(run()); watchdog=asyncio.create_task(guard())
        try:
            done,_=await asyncio.wait((worker,watchdog),return_when=asyncio.FIRST_COMPLETED)
            if watchdog in done and worker not in done:
                worker.cancel()
                await asyncio.gather(worker,return_exceptions=True)
                await send({"type":"websocket.close","code":1008})
            elif worker in done:
                await worker
        finally:
            for t in (worker,watchdog):
                if not t.done():
                    t.cancel()
            await asyncio.gather(worker,watchdog,return_exceptions=True)
