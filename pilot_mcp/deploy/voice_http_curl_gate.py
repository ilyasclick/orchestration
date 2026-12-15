#!/usr/bin/env python3
"""Transparent curl transport gate: every ChatGPT request waits for one budget token."""
from __future__ import annotations
import os
import json
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit, unquote
import uuid
import voice_http_rate as rate

CURL=(os.environ.get("ORCHVOICE_HTTP_TEST_CURL", "/usr/bin/curl")
      if "/engineering/vnext-20261128/packages/unified-http-rate-20261129-v1/" in __file__
      else "/usr/bin/curl")

def _mutation_body(args, error_code):
    values=[]
    for i,item in enumerate(args):
        if item=="--data-binary" and i+1<len(args):values.append(args[i+1])
        elif item in ("-d","--data","--data-raw","--data-urlencode","--data-ascii","--json","-F","--form","--form-string","-K","--config"):
            raise rate.RateUnavailable(error_code)
        elif item.startswith(("--data-binary=","--data=","--json=","--form=","--config=")):
            raise rate.RateUnavailable(error_code)
    if len(values)!=1:raise rate.RateUnavailable(error_code)
    try:
        v=values[0]
        if v.startswith("@"):
            p=Path(v[1:])
            if not p.is_file() or p.stat().st_size>65536:raise ValueError("invalid body")
            v=p.read_text(encoding="utf-8")
        def unique_pairs(pairs):
            result={}
            for k,value in pairs:
                if k in result:raise ValueError("duplicate key")
                result[k]=value
            return result
        body=json.loads(v,object_pairs_hook=unique_pairs)
    except (OSError,ValueError,UnicodeError):
        raise rate.RateUnavailable(error_code)
    if not isinstance(body,dict):raise rate.RateUnavailable(error_code)
    return body


def enforce_chat_mutation(method,url,args):
    """Only archive/title chat writes and the explicit ChatGPT Project API contract."""
    path=unquote(urlsplit(url).path).lower()
    if method=="DELETE" or ("delete" in path and method not in ("GET","HEAD","OPTIONS")):
        raise rate.RateUnavailable("CHAT_DELETE_USER_UI_ONLY")

    project_create = path == "/backend-api/projects"
    project_update = bool(re.fullmatch(r"/backend-api/projects/g-p-[0-9a-f]{32}",path))
    project_detail = bool(re.fullmatch(r"/backend-api/gizmos/g-p-[0-9a-f]{32}",path))
    if project_create:
        if method!="POST":raise rate.RateUnavailable("PROJECT_MUTATION_NOT_ALLOWED")
        body=_mutation_body(args,"PROJECT_MUTATION_BODY_UNVERIFIED")
        if (set(body)!={"name","instructions","memory_scope"}
                or not isinstance(body.get("name"),str) or not body["name"].strip()
                or len(body["name"])>120 or body.get("instructions")!=""
                or body.get("memory_scope") not in ("project_v2","unset")):
            raise rate.RateUnavailable("PROJECT_CREATE_CONTRACT_REJECTED")
        return
    if project_detail and method not in ("GET","HEAD","OPTIONS"):
        raise rate.RateUnavailable("PROJECT_MUTATION_NOT_ALLOWED")
    if project_update:
        if method!="PATCH":raise rate.RateUnavailable("PROJECT_MUTATION_NOT_ALLOWED")
        body=_mutation_body(args,"PROJECT_MUTATION_BODY_UNVERIFIED")
        if (set(body)!={"name","instructions","emoji","theme"}
                or not isinstance(body.get("name"),str) or not body["name"].strip()
                or not isinstance(body.get("instructions"),str)
                or len(body["instructions"])>12000):
            raise rate.RateUnavailable("PROJECT_UPDATE_CONTRACT_REJECTED")
        return
    if path.startswith("/backend-api/projects") and method not in ("GET","HEAD","OPTIONS"):
        raise rate.RateUnavailable("PROJECT_MUTATION_NOT_ALLOWED")
    if path.startswith("/backend-api/gizmos/") and not project_detail and method not in ("GET","HEAD","OPTIONS"):
        raise rate.RateUnavailable("PROJECT_MUTATION_NOT_ALLOWED")

    # Conversation metadata must not be changed through alternative verbs.
    metadata = bool(re.fullmatch(r"/backend-api/(?:conversation|conversations)(?:/[a-f0-9-]{16,64})?",path))
    if method not in ("GET","HEAD","OPTIONS","PATCH") and metadata and path!="/backend-api/conversation":
        raise rate.RateUnavailable("CHAT_MUTATION_NOT_ALLOWED")
    # All currently supported PATCH operations are these two chat metadata writes.
    if method not in ("PATCH","PUT"):return
    if method!="PATCH" or not re.fullmatch(r"/backend-api/conversation/[a-f0-9-]{16,64}",path):
        raise rate.RateUnavailable("CHAT_MUTATION_NOT_ALLOWED")
    body=_mutation_body(args,"CHAT_MUTATION_BODY_UNVERIFIED")
    if not ((set(body)=={"is_archived"} and body["is_archived"] is True)
            or (set(body)=={"title"} and isinstance(body["title"],str) and body["title"].strip())):
        raise rate.RateUnavailable("CHAT_DELETE_USER_UI_ONLY")

def parse(args):
    method="GET";urls=[];header=None
    i=0
    while i<len(args):
        item=args[i]
        if item in ("-X","--request") and i+1<len(args):
            method=args[i+1].upper();i+=2;continue
        if item in ("-D","--dump-header") and i+1<len(args):
            header=args[i+1];i+=2;continue
        if item=="--url" and i+1<len(args):
            urls.append(args[i+1]);i+=2;continue
        if item.startswith(("https://","http://")):
            urls.append(item)
        i+=1
    chat=[x for x in urls if urlsplit(x).hostname=="chatgpt.com"]
    if not chat:return None
    if len(chat)!=1 or len(urls)!=1:
        raise rate.RateUnavailable("MULTI_URL_NOT_SUPPORTED")
    if not re.fullmatch("[A-Z]{3,8}",method):
        raise rate.RateUnavailable("INVALID_HTTP_METHOD")
    enforce_chat_mutation(method,chat[0],args)
    ep,project=rate.endpoint(chat[0],method)
    if not ep:raise rate.RateUnavailable("UNCLASSIFIED_CHATGPT_REQUEST")
    return method,ep,project,header

def headers(path):
    result={};status=None
    try:
        for line in Path(path).read_text(errors="replace").splitlines():
            if line.startswith("HTTP/"):
                parts=line.split()
                if len(parts)>1 and parts[1].isdigit():
                    status=int(parts[1]);result={}
            elif ":" in line:
                key,value=line.split(":",1)
                key=key.strip().lower()
                if key in ("retry-after","x-ratelimit-scope"):
                    result[key]=value.strip()[:100]
    except (OSError,ValueError):pass
    return status,result

def main(argv):
    data=parse(argv)
    if data is None:
        os.execv(CURL,[CURL,*argv])
    method,ep,project,header=data
    wait_start=time.monotonic()
    from voice_rate_wait import AdmissionTrace
    trace=AdmissionTrace()
    try:
        admission=rate.acquire(ep,timeout=3600 if trace.path else None)
    except rate.RateUnavailable as exc:
        try:rate.log_denial(method,ep,project,str(exc),(time.monotonic()-wait_start)*1000)
        except Exception:pass
        raise
    finally:
        trace.finish()
    extra=[]
    tmp=None
    if not header:
        fd,tmp=tempfile.mkstemp(prefix="orch-http-headers-")
        os.close(fd)
        os.chmod(tmp,0o600)
        header=tmp
        extra=["-D",tmp]
    start=time.monotonic()
    child=None
    def terminate(sig,_frame):
        if child and child.poll() is None:
            try:os.killpg(child.pid,signal.SIGTERM)
            except ProcessLookupError:pass
            try:child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:os.killpg(child.pid,signal.SIGKILL)
                except ProcessLookupError:pass
        try:
            code,hs=headers(header)
            rate.record(method,ep,project,code,(time.monotonic()-start)*1000,
                        admission,hs,transport="CWA_CURL_INTERRUPTED",
                        request_id=os.environ.get("ORCHVOICE_REQUEST_ID"),exit_code=128+sig)
        except Exception:pass
        raise SystemExit(128+sig)
    previous={}
    for sig in (signal.SIGTERM,signal.SIGINT):
        previous[sig]=signal.signal(sig,terminate)
    try:
        # Inherit stdout/stderr unchanged: streaming SSE must not be buffered.
        child=subprocess.Popen([CURL,*argv,*extra],start_new_session=True)
        rc=child.wait()
        status,hs=headers(header)
        rate.record(method,ep,project,status,(time.monotonic()-start)*1000,
                    admission,hs,transport="CWA_CURL",trace_id=uuid.uuid4().hex[:16],
                    request_id=os.environ.get("ORCHVOICE_REQUEST_ID"),exit_code=rc)
        return rc
    finally:
        for sig,handler in previous.items():signal.signal(sig,handler)
        if tmp:
            try:Path(tmp).unlink()
            except OSError:pass

if __name__=="__main__":
    try:raise SystemExit(main(sys.argv[1:]))
    except rate.RateUnavailable as exc:
        # No request was sent when admission fails. Never print credentials.
        print("ORCHVOICE_HTTP_RATE_BLOCKED:"+str(exc),file=sys.stderr)
        raise SystemExit(75)
