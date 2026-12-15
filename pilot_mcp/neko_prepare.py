"""Client for the narrowly scoped local tenant registry broker."""
import json
import re
import socket
import threading
from contextlib import contextmanager

_BROKER_SLOTS=threading.BoundedSemaphore(3)

@contextmanager
def _broker_connection():
    """Bound concurrent broker requests; preserve the service connection limit."""
    if not _BROKER_SLOTS.acquire(timeout=45):
        raise TimeoutError("broker admission timeout")
    try:
        with socket.socket(socket.AF_UNIX) as s:
            yield s
    finally:
        _BROKER_SLOTS.release()

def prepare_neko_config(tenant: str) -> str:
    if not re.fullmatch(r"t_[0-9a-f]{32}", tenant):
        return "INVALID_TENANT"
    try:
        with _broker_connection() as s:
            s.settimeout(55)
            s.connect("/run/orchvoice-neko-prepare.sock")
            s.sendall((tenant+"\n").encode("ascii"))
            with s.makefile("rb") as f:
                status=json.loads(f.readline(512))["status"]
            if status in {"CONFIG_READY","CONFIG_CREATED","CONTAINER_UNAVAILABLE",
                          "CONTAINER_NOT_ELIGIBLE","CONTAINER_NOT_ISOLATED",
                          "UNKNOWN_TENANT","INVALID_TENANT","REGISTRY_NOT_TRUSTED",
                          "REGISTRY_CONFLICT","STATE_NOT_PRIVATE","PROVISION_ERROR",
                          "PROVISION_BUSY","HOST_CAPACITY_LIMIT","CONTAINER_PROVISION_FAILED"}:
                return status
    except (OSError,ValueError,KeyError,TypeError):
        pass
    return "PROVISION_ERROR"


def neko_request(operation: str, tenant: str) -> dict:
    if operation not in {"status","prepare","resolve"} or not re.fullmatch(r"t_[0-9a-f]{32}",tenant):
        return {"status":"INVALID_TENANT"}
    try:
        with _broker_connection() as s:
            s.settimeout(55)
            s.connect("/run/orchvoice-neko-prepare.sock")
            s.sendall((operation+" "+tenant+"\n").encode("ascii"))
            with s.makefile("rb") as f:
                row=json.loads(f.readline(512))
        if not isinstance(row,dict) or not isinstance(row.get("status"),str):
            return {"status":"PROVISION_ERROR"}
        if operation=="prepare" and row["status"] in {"CONFIG_READY","CONFIG_CREATED"}:
            if not isinstance(row.get("target_id"),str) or not re.fullmatch(r"[a-f0-9]{64}",row["target_id"]):
                return {"status":"PROVISION_ERROR"}
        return row
    except (OSError,ValueError,TypeError):
        return {"status":"PROVISION_ERROR"}

_LAUNCH_STATUSES = frozenset({
    "LAUNCH_STARTED", "LAUNCH_ALREADY_RUNNING", "LAUNCH_ALREADY_REQUESTED",
    "ALREADY_AUTHORIZED", "LAUNCH_REJECTED", "LAUNCH_FAILED", "PROVISION_BUSY",
})

def launch_neko_auth(tenant: str, attempt_id: str) -> str:
    """Request one tenant-bound launch. Never retry an uncertain submission."""
    if (not isinstance(tenant,str) or not re.fullmatch(r"t_[0-9a-f]{32}",tenant)
            or not isinstance(attempt_id,str) or not re.fullmatch(r"[a-f0-9]{32}",attempt_id)):
        return "LAUNCH_REJECTED"
    try:
        with _broker_connection() as s:
            s.settimeout(55)
            s.connect("/run/orchvoice-neko-prepare.sock")
            s.sendall(("launch "+tenant+" "+attempt_id+"\n").encode("ascii"))
            with s.makefile("rb") as f:
                raw=f.readline(512)
        if not raw.endswith(b"\n") or len(raw)>=512:
            return "LAUNCH_OUTCOME_UNVERIFIED"
        row=json.loads(raw)
        if not isinstance(row,dict) or not isinstance(row.get("status"),str):
            return "LAUNCH_OUTCOME_UNVERIFIED"
        status=row["status"]
        return status if status in _LAUNCH_STATUSES else "LAUNCH_OUTCOME_UNVERIFIED"
    except (OSError,ValueError,TypeError):
        return "LAUNCH_OUTCOME_UNVERIFIED"
