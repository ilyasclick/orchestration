#!/usr/bin/env python3
"""Conflict serialization only. All HTTP rate decisions live in voice_http_rate."""
import fcntl,hashlib,json,os,re,time
from contextlib import contextmanager
from pathlib import Path
import orchvoice_core as core

ROOT=core.BASE/"dispatch-locks"
WORKER=ROOT/"active-sdk-worker.json"

def cooldown():
    # Legacy API only: never gate a task or GET. The curl transport owns cooldown.
    return 0

def pause_on_rate_limit(code,retry_after=None):
    # HTTP 429 is accounted for exactly once by the transport wrapper.
    return None

def retry_after_seconds(obj):
    return None

def reset_on_success():
    return None

def blocked_receipt(op,remaining):
    # Retained for API compatibility; a rate wait never creates a terminal receipt.
    raise RuntimeError("TRANSPORT_RATE_WAIT_IS_NOT_TASK_FAILURE")

def _worker_identity(pid):
    if not isinstance(pid,int) or pid<=0:return None
    try:
        tail=Path(f"/proc/{pid}/stat").read_text().rsplit(")",1)[1].split()
        if tail[0]=="Z":return None
        cmd=Path(f"/proc/{pid}/cmdline").read_bytes()
        if b"voice_cwa_direct.py" not in cmd and b"voice_cwa_project.py" not in cmd:return None
        return tail[19]
    except (OSError,IndexError):return None

def note_result(result):
    obs=result.get("cwa_observation") or {}
    pid=obs.get("sdk_worker_pid")
    ident=_worker_identity(pid) if not obs.get("sdk_worker_exited") else None
    ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
    core.atomic_json(WORKER,{"worker_pid":pid if ident else None,
                             "worker_identity":ident,"updated_at":time.time()})

def target_identity(op):
    url=op.get("url","")
    if op.get("action")=="send_project":
        m=re.fullmatch(r"https://chatgpt\.com/g/(g-p-[0-9a-f]{32})(?:-[a-z0-9-]+)?/project/?",url)
        if not m:raise ValueError("INVALID_DISPATCH_PROJECT")
        return "project:"+m.group(1)
    m=re.fullmatch(r"https://chatgpt\.com/g/(g-p-[0-9a-f]{32})(?:-[a-z0-9-]+)?/c/([0-9a-f-]{16,64})",url)
    if not m:raise ValueError("INVALID_DISPATCH_CHAT")
    return "chat:"+m.group(1)+":"+m.group(2)

@contextmanager
def claim(op,wait_seconds=600):
    ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
    identity=target_identity(op)
    key=hashlib.sha256(identity.encode()).hexdigest()
    start=time.monotonic()
    with (ROOT/("target-"+key+".lock")).open("a+") as target, (ROOT/"account-slot-0.lock").open("a+") as slot:
        for lock in (target,slot):
            os.chmod(lock.name,0o600)
            while True:
                try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);break
                except BlockingIOError:
                    if time.monotonic()-start>=wait_seconds:raise TimeoutError("DISPATCH_LOCK_TIMEOUT")
                    time.sleep(0.25)
        while True:
            try:worker=json.loads(WORKER.read_text()) if WORKER.is_file() else {}
            except (ValueError,OSError):worker={}
            pid=worker.get("worker_pid")
            active=bool(worker.get("worker_identity") and _worker_identity(pid)==worker["worker_identity"])
            if not active:break
            if time.monotonic()-start>=wait_seconds:raise TimeoutError("ACTIVE_SDK_WORKER_TIMEOUT")
            time.sleep(0.25)
        yield {"slot":0,"target_key":key,
               "wait_seconds":round(time.monotonic()-start,3),"blocked":0}
