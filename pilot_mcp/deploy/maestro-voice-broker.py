#!/usr/bin/env python3
"""Root-owned broker for tenant-isolated OrchVoice HTTP runners."""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time
import select
from collections import OrderedDict
import uuid
import re
import hashlib

SOCKET = Path("/run/maestro-voice/broker.sock")
REGISTRY = Path("/etc/orchestration-mcp/voice-tenants.json")
RUNNER = "/usr/local/libexec/maestro-voice-runner.py"
PYTHON = "/var/lib/orch-voice/direct-http-venv/bin/python"
MAX_REQUEST = 65536
OPS = {
    "status", "projects", "chats", "read", "response", "search",
    "create", "send", "rename", "archive",
    "project_get", "project_instructions_set", "project_create",
    "file_roots", "library_download", "library_upload",
}
locks: dict[str, threading.Lock] = {}
locks_guard = threading.Lock()
# No disk persistence; identity and auth-file generation are part of every cache key.
READ_TTL = {"projects": 120, "chats": 30, "read": 10, "response": 10}
WRITE_OPS = {"create", "send", "rename", "archive", "project_instructions_set", "project_create", "library_upload", "library_download"}
cache_guard = threading.Lock()
cache = OrderedDict()
CACHE_MAX_BYTES = 2 * 1024 * 1024
CACHE_MAX_ENTRY = 128 * 1024
CACHE_MAX_COUNT = 128

def peer_gone(conn):
    if conn is None:
        return False
    poll = select.poll()
    poll.register(conn, select.POLLHUP | select.POLLERR | select.POLLNVAL)
    return bool(poll.poll(0))

PID = re.compile(r"g-p-[0-9a-f]{32}")
CID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
TARGET = re.compile(r"https://chatgpt\.com/g/(g-p-[0-9a-f]{32})/(?:project|c/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}))")

def target_scope(args):
    pid, cid = args.get("project_id"), args.get("chat_id")
    url = args.get("url")
    if url is not None:
        match = TARGET.fullmatch(url) if isinstance(url, str) else None
        if not match:
            return None, None
        upid, ucid = match.groups()
        if (pid is not None and pid != upid) or (cid is not None and cid != ucid):
            return None, None
        pid, cid = upid, ucid
    if not isinstance(pid,str) or not PID.fullmatch(pid):
        return None, None
    if cid is not None and (not isinstance(cid,str) or not CID.fullmatch(cid)):
        return None, None
    return pid, cid

def cache_clear(tenant, operation=None, args=None):
    if operation == "library_download":
        return
    pid, cid = target_scope(args or {})
    scoped = operation in {"send", "rename", "archive", "project_instructions_set", "create", "library_upload"} and pid is not None
    if operation in {"rename", "archive"} and cid is None:
        scoped = False
    if operation in {"send", "library_upload"} and cid is None and (args or {}).get("action") != "send_project":
        scoped = False
    count = 0
    with cache_guard:
        for key in list(cache):
            if key[0] != tenant:
                continue
            if not scoped:
                remove = True
            else:
                op, kargs = key[9], json.loads(key[10])
                kpid, kcid = kargs.get("project_id"), kargs.get("chat_id")
                if operation == "project_instructions_set":
                    remove = op == "projects" or (op == "chats" and kpid in (None,pid)) or (op == "read" and kpid == pid)
                else:
                    remove = ((op == "chats" and kpid in (None,pid)) or
                              (op == "read" and cid is not None and kcid == cid))
            if remove:
                del cache[key]
                count += 1
    if count:
        print("MAESTRO_HTTP_CACHE_INVALIDATED operation="+str(operation)+" count="+str(count)+" scoped="+str(scoped).lower(), flush=True)


def cache_get(key, ttl):
    now = time.monotonic()
    with cache_guard:
        item = cache.get(key)
        if item is None:
            return None
        stamp, raw = item
        if now-stamp >= ttl:
            del cache[key]
            return None
        cache.move_to_end(key)
        return {**json.loads(raw), "cache_hit": True, "snapshot_age_ms": int((now-stamp)*1000)}

def cache_put(key, result):
    raw = json.dumps(result, ensure_ascii=False).encode("utf-8")
    if len(raw) > CACHE_MAX_ENTRY:
        return
    with cache_guard:
        cache[key] = (time.monotonic(), raw)
        cache.move_to_end(key)
        while len(cache) > CACHE_MAX_COUNT or sum(len(v[1]) for v in cache.values()) > CACHE_MAX_BYTES:
            cache.popitem(last=False)



def fail(code: str) -> dict:
    return {"status": code, "transport": "CWA_DIRECT_HTTP", "fallback_used": False}


def load_registry() -> dict:
    data = json.loads(REGISTRY.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != "maestro-voice-tenants-v1":
        raise RuntimeError("REGISTRY_INVALID")
    return data["tenants"]


def tenant_lock(tenant: str) -> threading.Lock:
    with locks_guard:
        return locks.setdefault(tenant, threading.Lock())


def invoke(request: dict, conn=None) -> dict:
    if not isinstance(request, dict):
        return fail("INVALID_REQUEST")
    tenant = request.get("tenant")
    operation = request.get("operation")
    if not isinstance(tenant, str) or not tenant.startswith("t_") or len(tenant) != 34:
        return fail("INVALID_TENANT")
    if operation not in OPS:
        return fail("UNSUPPORTED_OPERATION")
    try:
        spec = load_registry().get(tenant)
    except Exception:
        return fail("REGISTRY_UNAVAILABLE")
    if not isinstance(spec, dict):
        return fail("TENANT_NOT_PROVISIONED")
    auth = Path(spec["auth_file"])
    base = Path(spec["base"])
    if not auth.is_file():
        return {**fail("AUTH_REQUIRED"), "tenant": tenant,
                "auth_present": False, "base_present": base.is_dir()}
    args = request.get("args")
    if not isinstance(args, dict):
        return fail("INVALID_ARGUMENTS")
    args = dict(args)
    cache_allowed = args.pop("_maestro_cache_read", False) is True and operation in READ_TTL
    # read and response share the exact same runner implementation.
    cache_op = "read" if operation == "response" else operation
    timeout = request.get("timeout", 120)
    if not isinstance(timeout, int) or not 1 <= timeout <= 600:
        return fail("INVALID_TIMEOUT")
    deadline = time.monotonic() + timeout
    request_id = request.get("request_id")
    if not isinstance(request_id, str) or len(request_id) > 80:
        request_id = uuid.uuid4().hex
    env = {
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "PYTHONPATH": "/var/lib/orch-voice/tools",
        "ORCHVOICE_BASE": str(base),
        "ORCHVOICE_CWA_AUTH_FILE": str(auth),
        "ORCHVOICE_REQUEST_ID": request_id,
        "ORCHVOICE_CWA_PROXY": "socks5h://vpn.tdrezerv.com:19083",
    }
    command = [PYTHON, "-B", RUNNER]
    try:
        uid = int(spec["uid"])
        gid = int(spec["gid"])
    except (KeyError, TypeError, ValueError):
        return fail("REGISTRY_INVALID")

    lock = tenant_lock(tenant)
    acquired = False
    try:
        # Count queue wait in the client deadline; skip abandoned work before starting.
        while not acquired:
            if peer_gone(conn):
                print("MAESTRO_HTTP_QUEUE_CANCELLED reason=client_disconnected", flush=True)
                return fail("BROKER_CLIENT_DISCONNECTED")
            remaining = deadline-time.monotonic()
            if remaining <= 0:
                return fail("BROKER_QUEUE_TIMEOUT")
            acquired = lock.acquire(timeout=min(0.25, remaining))
        if peer_gone(conn):
            return fail("BROKER_CLIENT_DISCONNECTED")
        remaining = deadline-time.monotonic()
        if remaining <= 0:
            return fail("BROKER_QUEUE_TIMEOUT")
        st = auth.stat()
        key = (tenant, str(auth), str(base), uid, gid, st.st_dev, st.st_ino,
               st.st_mtime_ns, st.st_ctime_ns, cache_op,
               json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(",",":")))
        if cache_allowed:
            cached = cache_get(key, READ_TTL[operation])
            if cached is not None:
                print("MAESTRO_HTTP_CACHE_HIT operation="+operation, flush=True)
                return {**cached, "tenant": tenant, "transport": "CWA_DIRECT_HTTP", "fallback_used": False}
        if operation in WRITE_OPS:
            cache_clear(tenant, operation, args)
        elif operation in READ_TTL:
            with cache_guard:
                cache.pop(key, None)
        try:
            pid, _ = target_scope(args)
            project_tag = hashlib.sha256(pid.encode()).hexdigest()[:12] if pid else "unknown"
            safe_request_id = request_id if re.fullmatch(r"[A-Za-z0-9_-]{8,64}",request_id) else "unknown"
            print("MAESTRO_HTTP_DISPATCH operation="+operation+" project="+project_tag+" request_id="+safe_request_id, flush=True)
            proc = subprocess.run(
                command,
                input=json.dumps({"operation": operation, "args": args}, ensure_ascii=False),
                text=True, capture_output=True, cwd="/", env=env,
                user=uid, group=gid, extra_groups=[gid], umask=0o077,
                timeout=remaining, check=False,
            )
        finally:
            # Even an ambiguous or failed write invalidates affected snapshots.
            if operation in WRITE_OPS:
                cache_clear(tenant, operation, args)
        if proc.returncode != 0:
            return {**fail("EXECUTION_FAILED"), "tenant": tenant}
        try:
            result = json.loads(proc.stdout.strip())
        except (TypeError, ValueError):
            return {**fail("RUNNER_RESULT_INVALID"), "tenant": tenant}
        if not isinstance(result, dict):
            return {**fail("RUNNER_RESULT_INVALID"), "tenant": tenant}
        if operation in READ_TTL and result.get("status") == "OK":
            # A fresh read can prime a later opt-in read, never the reverse.
            cache_put(key, result)
        return {**result, "cache_hit": False, "tenant": tenant,
                "transport": "CWA_DIRECT_HTTP", "fallback_used": False}
    except subprocess.TimeoutExpired:
        return {**fail("EXECUTION_TIMEOUT"), "tenant": tenant}
    except Exception as exc:
        return {**fail("EXECUTION_FAILED"), "tenant": tenant,
                "error_class": type(exc).__name__, "errno": getattr(exc, "errno", None)}
    finally:
        if acquired:
            lock.release()


def handle(conn: socket.socket) -> None:
    try:
        conn.settimeout(10)
        data = bytearray()
        while len(data) <= MAX_REQUEST:
            chunk = conn.recv(min(65536, MAX_REQUEST+1-len(data)))
            if not chunk:
                break
            data.extend(chunk)
        if len(data) > MAX_REQUEST:
            result = fail("REQUEST_TOO_LARGE")
        else:
            try:
                result = invoke(json.loads(data.decode("utf-8")), conn)
            except (UnicodeDecodeError, ValueError):
                result = fail("INVALID_REQUEST")
        if not peer_gone(conn):
            conn.sendall((json.dumps(result, ensure_ascii=False) + "\n").encode("utf-8"))
    except (BrokenPipeError, ConnectionResetError, TimeoutError):
        # Caller closed or timed out. Do not retry or rerun an operation.
        pass
    finally:
        conn.close()


def main() -> None:
    SOCKET.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    try:
        SOCKET.unlink()
    except FileNotFoundError:
        pass
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(SOCKET))
    os.chmod(SOCKET, 0o660)
    import grp
    os.chown(SOCKET, 0, grp.getgrnam("orch-mcp").gr_gid)
    server.listen(32)
    while True:
        conn, _ = server.accept()
        threading.Thread(target=handle, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    main()
