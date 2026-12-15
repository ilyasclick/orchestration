"""Loopback-only HTTP/WS transport for a previously authenticated gateway binding."""
from __future__ import annotations

import asyncio
import http.client
import json
import re
from http.cookies import SimpleCookie, CookieError
from urllib.parse import quote, parse_qsl, urlencode, urlsplit

from starlette.responses import Response
from websockets.asyncio.client import connect

from .neko_prepare import neko_request
from .neko_sso import ROOT as SSO_ROOT

PREFIX="/voice/neko/"
ORIGIN="https://maestro.tdrezerv.com"
MAX_BODY=128*1024
MAX_REPLY=16*1024*1024
COOKIE_NAME=re.compile(r"[A-Za-z0-9_-]{1,64}")
REQUEST_HEADERS={"accept","accept-language","content-type","if-modified-since","if-none-match","range","user-agent"}
RESPONSE_HEADERS={"content-type","content-encoding","content-range","accept-ranges","etag","last-modified","vary","content-disposition"}

def resolve(tenant, target_id):
    r=neko_request("resolve",tenant)
    port=r.get("port")
    if (r.get("status")!="TARGET_READY" or r.get("target_id")!=target_id
            or type(port) is not int or not 1024<=port<=65535):
        return None
    return port

def request_target(scope):
    path=scope.get("path","")
    if not path.startswith(PREFIX):
        raise ValueError("invalid path")
    suffix=path[len(PREFIX):]
    if "\\" in suffix or any(ord(c)<32 or ord(c)==127 for c in suffix) or any(x in (".","..") for x in suffix.split("/")) or suffix.startswith("/"):
        raise ValueError("invalid path")
    query=scope.get("query_string",b"").decode("ascii")
    # Native bearer tokens must not leak between gateway attempts or be used as routing input.
    query=urlencode([(k,v) for k,v in parse_qsl(query,keep_blank_values=True,max_num_fields=100) if k.lower()!="token"])
    prefix=PREFIX if scope.get("maestro_neko_native_oauth") else "/"
    return prefix+quote(suffix,safe="/!$&'()*+,;=:@-._~")+("?" + query if query else "")

def upstream_headers(scope):
    h={}
    for k,v in scope.get("headers",[]):
        k=k.decode("ascii").lower()
        if k in REQUEST_HEADERS:
            h[k]=v.decode("latin1")
    h["Host"]="maestro.tdrezerv.com"
    h["X-Forwarded-Proto"]="https"
    h["Origin"]=ORIGIN
    # Only cookies explicitly bound to this gateway attempt are forwarded.
    attempt=scope["maestro_neko_attempt"]
    prefix="mn_"+attempt+"_"
    cookies=SimpleCookie()
    try:
        for k,v in scope.get("maestro_neko_cookie_headers",[]):
            if k==b"cookie":
                cookies.load(v.decode("latin1"))
        pairs=[]
        for k,m in cookies.items():
            name=k[len(prefix):] if k.startswith(prefix) else ""
            if COOKIE_NAME.fullmatch(name):
                pairs.append(name+"="+m.coded_value)
        if pairs:
            h["Cookie"]="; ".join(pairs)
    except CookieError:
        pass
    return h

def response_headers(headers, attempt, *, native=False, request_path=""):
    out=[]
    for k,v in headers:
        key=k.lower()
        if key in RESPONSE_HEADERS:
            out.append((key.encode("ascii"),v.encode("latin1")))
        elif key=="set-cookie":
            try:
                cookies=SimpleCookie()
                cookies.load(v)
                for name,old in cookies.items():
                    if not COOKIE_NAME.fullmatch(name):
                        continue
                    new=SimpleCookie()
                    scoped="mn_"+attempt+"_"+name
                    new[scoped]=old.value
                    m=new[scoped]
                    m["path"]=PREFIX
                    m["secure"]=True
                    m["httponly"]=True
                    m["samesite"]="Strict"
                    # The gate enforces its own expiry on every request.
                    if old["max-age"]:
                        m["max-age"]=str(min(900,int(old["max-age"])))
                    if old["expires"]:
                        m["expires"]=old["expires"]
                    out.append((b"set-cookie",m.OutputString().encode("latin1")))
            except (CookieError,ValueError):
                continue
        elif key=="location":
            u=urlsplit(v)
            if not u.scheme and not u.netloc and v.startswith("/") and not v.startswith("//"):
                if native and (u.path==PREFIX.rstrip("/") or u.path.startswith(PREFIX)):
                    if u.path==PREFIX.rstrip("/"):
                        v=PREFIX+("?" + u.query if u.query else "")
                    location=v
                else:
                    location=PREFIX.rstrip("/")+v
                out.append((b"location",location.encode("latin1")))
            elif (native and request_path==PREFIX+"api/oauth/login" and u.scheme=="https"
                  and u.netloc=="maestro.tdrezerv.com" and u.path==SSO_ROOT+"authorize"
                  and not u.fragment):
                out.append((b"location",v.encode("latin1")))
            else:
                raise ValueError("untrusted redirect")
    return out

def http_request(port,method,path,headers,body,attempt,*,native=False):
    c=http.client.HTTPConnection("127.0.0.1",port,timeout=12)
    try:
        c.request(method,path,body=body if body else None,headers=headers)
        r=c.getresponse()
        data=r.read(MAX_REPLY+1)
        if len(data)>MAX_REPLY:
            raise ValueError("response too large")
        raw_headers=r.getheaders()
        h=response_headers(raw_headers,attempt,native=native,request_path=path.split("?",1)[0])
        # Native Neko uses HttpOnly session cookies; do not put a native bearer
        # token into browser localStorage shared by different gateway attempts.
        if path.split("?",1)[0]=="/api/login" and 200<=r.status<300:
            if not any(k==b"set-cookie" for k,v in h):
                raise ValueError("native cookie unavailable")
            data=b"{}"
            h=[(k,v) for k,v in h if k not in (b"content-type",b"content-encoding")]
            h.append((b"content-type",b"application/json"))
        if (native and method=="GET" and r.status==200 and path.split("?",1)[0] in (PREFIX,PREFIX+"index.html")
                and any(k==b"content-type" and b"text/html" in v.lower() for k,v in h)
                and not any(k==b"content-encoding" and v.lower()!=b"identity" for k,v in h)):
            script=b"""<script>(function(){const url='/voice/oauth/entry?result=';const deadline=Date.now()+900000;async function check(){if(Date.now()>deadline){location.replace(url+'page');return;}try{const r=await fetch(url+'1',{credentials:'same-origin',cache:'no-store'});if(r.ok){const d=await r.json();if(d.status==='AUTHORIZED_LOCAL'||d.status==='SESSION_CLOSED'){location.replace(url+'page');return;}}}catch(e){}setTimeout(check,5000);}setTimeout(check,2000);})();</script>"""
            data=data.replace(b"</body>",script+b"</body>",1) if b"</body>" in data else data+script
            h=[(k,v) for k,v in h if k not in (b"etag",b"last-modified",b"content-range",b"accept-ranges")]
        return r.status,h,data
    finally:
        c.close()

async def backend(scope,receive,send):
    typ=scope["type"]
    native=scope.get("maestro_neko_native_oauth",False)
    api_prefix=PREFIX if native else "/"
    try:
        port=await asyncio.to_thread(resolve,scope["maestro_neko_tenant"],scope["maestro_neko_target"])
        if not port:
            raise ValueError("unavailable target")
        path=request_target(scope)
        headers=upstream_headers(scope)
    except Exception:
        if typ=="websocket":
            return await send({"type":"websocket.close","code":1008})
        return await Response("Neko target unavailable.",status_code=503)(scope,receive,send)
    if typ=="http":
        method=scope.get("method","")
        if method not in {"GET","HEAD","POST","PUT","PATCH","DELETE"}:
            return await Response("Method denied.",status_code=405)(scope,receive,send)
        if path.split("?",1)[0].startswith(api_prefix+"api/filetransfer") or (native and path.split("?",1)[0]==api_prefix+"api/login"):
            return await Response("File transfer disabled.",status_code=403)(scope,receive,send)
        body=bytearray()
        while True:
            m=await receive()
            if m["type"]=="http.disconnect":
                return
            body.extend(m.get("body",b""))
            if len(body)>MAX_BODY:
                return await Response("Request too large.",status_code=413)(scope,receive,send)
            if not m.get("more_body"):
                break
        try:
            status,h,data=await asyncio.to_thread(http_request,port,method,path,headers,bytes(body),scope["maestro_neko_attempt"],native=native)
        except (OSError,ValueError,http.client.HTTPException):
            return await Response("Neko upstream unavailable.",status_code=502)(scope,receive,send)
        await send({"type":"http.response.start","status":status,"headers":h})
        await send({"type":"http.response.body","body":b"" if method=="HEAD" else data})
        return
    if typ!="websocket" or path.split("?",1)[0]!=api_prefix+"api/ws":
        return await send({"type":"websocket.close","code":1008})
    m=await receive()
    if m["type"]!="websocket.connect":
        return
    accepted=False
    try:
        wsheaders={k:v for k,v in headers.items() if k in ("Cookie","X-Forwarded-Proto")}
        async with connect("ws://127.0.0.1:"+str(port)+path,origin=ORIGIN,
                           additional_headers=wsheaders,proxy=None,open_timeout=8,
                           close_timeout=2,max_size=1024*1024,max_queue=16) as upstream:
            await send({"type":"websocket.accept"})
            accepted=True
            async def to_neko():
                while True:
                    m=await receive()
                    if m["type"]=="websocket.disconnect":
                        return
                    if m.get("text") is not None:
                        await upstream.send(m["text"])
                    elif m.get("bytes") is not None:
                        await upstream.send(m["bytes"])
            async def to_browser():
                async for data in upstream:
                    await send({"type":"websocket.send",("text" if isinstance(data,str) else "bytes"):data})
            tasks=[asyncio.create_task(to_neko()),asyncio.create_task(to_browser())]
            try:
                await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
            finally:
                for t in tasks:
                    if not t.done(): t.cancel()
                await asyncio.gather(*tasks,return_exceptions=True)
    except (OSError,TimeoutError,Exception):
        # Never log upstream headers or native session data.
        pass
    finally:
        await send({"type":"websocket.close","code":1000 if accepted else 1008})
