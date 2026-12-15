"""Confidential OAuth client federation from a verified Maestro attempt to native Neko.
No Google credentials, ChatGPT credentials, or native session tokens are transferred.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import os
import re
import stat
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode

from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

from .voice_auth import TENANT, ATTEMPT, TARGET, TOKEN
from .voice_google import token, equal
from .voice_link import COOKIE, NEKO_PATH, HEADERS

ROOT = "/voice/oauth/neko/"
ORIGIN = "https://maestro.tdrezerv.com"
REDIRECT = ORIGIN + NEKO_PATH + "api/oauth/callback"
SCOPE = "profile"
KEY_PATH = Path("/etc/orchestration-mcp/neko-sso.key")
CODE_TTL = 60
ACCESS_TTL = 30
MAX_GRANTS = 3
PKCE = re.compile(r"[A-Za-z0-9_-]{43}")
VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")


def client_secret(key, tenant):
    if not isinstance(key, bytes) or len(key) != 32 or not TENANT.fullmatch(tenant):
        raise ValueError("Invalid OAuth client")
    return hmac.new(key, b"maestro-neko-client-v1\0" + tenant.encode("ascii"), hashlib.sha256).hexdigest()


def read_key(path=KEY_PATH):
    for parent in path.parents:
        s=parent.stat(follow_symlinks=False)
        if not stat.S_ISDIR(s.st_mode) or s.st_uid or s.st_mode & 0o022:
            raise ValueError("Untrusted key directory")
    fd=os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        s=os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_uid or s.st_mode & 0o037 or s.st_size != 32:
            raise ValueError("Untrusted client key")
        return f.read(33)


def challenge(verifier):
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")


def clean_params(pairs, names):
    if len(pairs) != len(names) or {k for k,v in pairs} != names:
        return None
    if any(not isinstance(v,str) or not v or len(v)>512 or any(ord(x)<32 or ord(x)>126 for x in v) for k,v in pairs):
        return None
    return dict(pairs)


def valid(pattern, value):
    return isinstance(value,str) and pattern.fullmatch(value) is not None


class NativeOAuth:
    def __init__(self, links, key, eligible, *, clock=time.time):
        if links.origin != ORIGIN or len(key)!=32:
            raise ValueError("Native OAuth configuration")
        self.links=links
        self.attempts=links.attempts
        self.key=key
        self.eligible=eligible
        self.clock=clock
        with self.attempts.db() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS native_oauth_grants (
                    code_hash TEXT PRIMARY KEY,
                    attempt_id TEXT NOT NULL REFERENCES attempts(id),
                    tenant TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    state_hash TEXT NOT NULL,
                    challenge TEXT NOT NULL,
                    code_expires REAL NOT NULL,
                    used_at REAL,
                    access_hash TEXT UNIQUE,
                    access_expires REAL,
                    info_used_at REAL,
                    UNIQUE(attempt_id,state_hash)
                );
                CREATE INDEX IF NOT EXISTS native_oauth_attempt ON native_oauth_grants(attempt_id);
            """)

    def active(self,c,attempt,tenant,target,now):
        row=c.execute("""
            SELECT a.expires FROM attempts a
            JOIN browser_oauth o ON o.attempt_id=a.id
            JOIN link_bindings b ON b.attempt_id=a.id
            WHERE a.id=? AND a.tenant=? AND b.target_id=?
            AND a.state='ACTIVE' AND a.expires>? AND a.browser_hash IS NOT NULL
            AND b.confirmation_hash IS NULL AND o.launch_state='READY'
        """,(attempt,tenant,target,now)).fetchone()
        return row[0] if row else None

    def still_eligible(self,tenant,target):
        if not valid(TENANT,tenant) or not valid(TARGET,target) or not self.eligible(tenant) or not self.links.enabled(tenant):
            return False
        t=self.links.resolver(tenant)
        return bool(t and equal(t.target_id,target) and t.auth_state in ("AUTH_REQUIRED","AUTH_EXPIRED"))

    def issue(self,cookie,p):
        if not p or p["response_type"]!="code" or p["redirect_uri"]!=REDIRECT or p["scope"]!=SCOPE or p["code_challenge_method"]!="S256" or not valid(PKCE,p["code_challenge"]) or not valid(TOKEN,p["state"]) or not valid(TENANT,p["client_id"]):
            return None
        if not isinstance(cookie,str) or len(cookie.split("."))!=2:
            return None
        attempt,browser=cookie.split(".")
        if not valid(ATTEMPT,attempt) or not valid(TOKEN,browser):
            return None
        binding=self.links.browser_binding(cookie)
        tenant=p["client_id"]
        if not binding or not equal(binding["tenant"],tenant) or not self.eligible(tenant) or not self.attempts.is_oauth_attempt(attempt):
            return None
        target=binding["target_id"]
        now=self.clock()
        code=token()
        digest=self.attempts.digest
        with self.attempts.db() as c:
            c.execute("BEGIN IMMEDIATE")
            expires=self.active(c,attempt,tenant,target,now)
            if not expires:
                return None
            row=c.execute("SELECT browser_hash FROM attempts WHERE id=?",(attempt,)).fetchone()
            if not row or not equal(row[0],digest(browser)):
                return None
            if c.execute("SELECT COUNT(*) FROM native_oauth_grants WHERE attempt_id=?",(attempt,)).fetchone()[0]>=MAX_GRANTS:
                return None
            if c.execute("SELECT 1 FROM native_oauth_grants WHERE attempt_id=? AND state_hash=?",(attempt,digest(p["state"]))).fetchone():
                return None
            c.execute("INSERT INTO native_oauth_grants(code_hash,attempt_id,tenant,target_id,state_hash,challenge,code_expires) VALUES(?,?,?,?,?,?,?)",(digest(code),attempt,tenant,target,digest(p["state"]),p["code_challenge"],min(expires,now+CODE_TTL)))
        return code

    def redeem(self,p):
        if not p or p["grant_type"]!="authorization_code" or p["redirect_uri"]!=REDIRECT or not valid(TENANT,p["client_id"]) or not valid(TOKEN,p["code"]) or not valid(VERIFIER,p["code_verifier"]):
            return None
        tenant=p["client_id"]
        if not self.eligible(tenant) or not equal(p["client_secret"],client_secret(self.key,tenant)):
            return None
        digest=self.attempts.digest
        code_hash=digest(p["code"])
        now=self.clock()
        with self.attempts.db() as c:
            row=c.execute("SELECT target_id FROM native_oauth_grants WHERE code_hash=? AND tenant=? AND used_at IS NULL AND code_expires>?",(code_hash,tenant,now)).fetchone()
        if not row or not self.still_eligible(tenant,row[0]):
            return None
        target=row[0]
        access=token()
        with self.attempts.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT attempt_id,challenge FROM native_oauth_grants WHERE code_hash=? AND tenant=? AND target_id=? AND used_at IS NULL AND code_expires>?",(code_hash,tenant,target,now)).fetchone()
            if not row or not equal(row[1],challenge(p["code_verifier"])):
                return None
            expires=self.active(c,row[0],tenant,target,now)
            if not expires:
                return None
            ttl=min(ACCESS_TTL,expires-now)
            if ttl<1:
                return None
            c.execute("UPDATE native_oauth_grants SET used_at=?,access_hash=?,access_expires=? WHERE code_hash=?",(now,digest(access),now+ttl,code_hash))
        return {"access_token":access,"token_type":"Bearer","expires_in":int(ttl)}

    def profile(self,access):
        if not valid(TOKEN,access):
            return None
        digest=self.attempts.digest(access)
        now=self.clock()
        with self.attempts.db() as c:
            row=c.execute("SELECT tenant,target_id FROM native_oauth_grants WHERE access_hash=? AND info_used_at IS NULL AND access_expires>?",(digest,now)).fetchone()
        if not row or not self.still_eligible(*row):
            return None
        tenant,target=row
        with self.attempts.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT attempt_id FROM native_oauth_grants WHERE access_hash=? AND tenant=? AND target_id=? AND info_used_at IS NULL AND access_expires>?",(digest,tenant,target,now)).fetchone()
            if not row or not self.active(c,row[0],tenant,target,now):
                return None
            c.execute("UPDATE native_oauth_grants SET info_used_at=?,access_hash=NULL WHERE access_hash=?",(now,digest))
        return {"sub":tenant,"name":"Personal workspace"}

    @staticmethod
    def denied(status=400):
        return JSONResponse({"error":"invalid_grant"},status_code=status,headers=HEADERS)

    async def authorize(self,request):
        if request.headers.get("sec-fetch-site") not in (None,"same-origin","none"):
            return self.denied(403)
        if len(request.scope.get("query_string",b""))>4096:
            return self.denied()
        p=clean_params(request.query_params.multi_items(),{"response_type","client_id","redirect_uri","scope","state","code_challenge","code_challenge_method"})
        try:
            code=await asyncio.to_thread(self.issue,request.cookies.get(COOKIE),p)
        except Exception:
            return self.denied(403)
        if not code:
            return self.denied(403)
        return RedirectResponse(REDIRECT+"?"+urlencode({"state":p["state"],"code":code}),303,headers=HEADERS)

    async def exchange(self,request):
        if request.headers.get("content-type","").split(";")[0]!="application/x-www-form-urlencoded" or request.headers.get("origin") or request.headers.get("cookie"):
            return self.denied()
        try:
            buf=bytearray()
            async for chunk in request.stream():
                buf.extend(chunk)
                if len(buf)>4096:
                    return self.denied()
            p=clean_params(parse_qsl(buf.decode("ascii"),strict_parsing=True,max_num_fields=6),{"grant_type","code","redirect_uri","client_id","client_secret","code_verifier"})
            data=await asyncio.to_thread(self.redeem,p)
        except Exception:
            return self.denied()
        return JSONResponse(data,headers=HEADERS) if data else self.denied()

    async def userinfo(self,request):
        h=request.headers.get("authorization","")
        if request.headers.get("origin") or request.headers.get("cookie") or not h.startswith("Bearer "):
            return self.denied(401)
        try:
            data=await asyncio.to_thread(self.profile,h[7:])
        except Exception:
            return self.denied(401)
        return JSONResponse(data,headers=HEADERS) if data else self.denied(401)

    def register_routes(self,mcp):
        mcp.custom_route(ROOT+"authorize",methods=["GET"],include_in_schema=False)(self.authorize)
        mcp.custom_route(ROOT+"token",methods=["POST"],include_in_schema=False)(self.exchange)
        mcp.custom_route(ROOT+"userinfo",methods=["GET"],include_in_schema=False)(self.userinfo)
