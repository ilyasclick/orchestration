"""Durable tenant-scoped HTTP queue for Maestro voice operations."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from .store import PilotError, Store
from .voice_transport import call

ALLOWED = {"send_chat", "send_project", "archive", "rename"}
MAX_PENDING_PER_TENANT = 16
TERMINAL = {"DONE", "FAILED_NO_SIDE_EFFECT", "NEEDS_RECONCILIATION", "CANCELLED_BY_OWNER"}


def canonical(value: dict) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class LiveQueue:
    def __init__(self, store: Store):
        self.store = store

    def submit(self, tenant: str, action: str, target: str, payload: dict, approval_ref: str) -> dict:
        if action not in ALLOWED or not isinstance(target, str) or not target or len(target) > 1000:
            raise PilotError("INVALID_INPUT", "Unsupported or invalid voice operation.")
        if not isinstance(payload, dict) or not isinstance(approval_ref, str) or not approval_ref.strip():
            raise PilotError("INVALID_INPUT", "Durable approval and payload are required.")
        task_id = payload.get("task_id")
        if not isinstance(task_id, str) or not 8 <= len(task_id) <= 64:
            raise PilotError("INVALID_INPUT", "A stable task_id is required.")
        body = {"action": action, "target": target, "payload": payload, "approval_ref": approval_ref}
        intent_sha = digest(canonical(body))
        now = time.time()
        with self.store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            old = c.execute("SELECT intent_sha,state FROM voice_tasks WHERE tenant=? AND task_id=?", (tenant, task_id)).fetchone()
            if old:
                if old["intent_sha"] != intent_sha:
                    raise PilotError("TASK_ID_CONFLICT", "Task ID has a different immutable intent.")
                return {"status": "ALREADY_QUEUED_OR_TERMINAL", "task_id": task_id, "state": old["state"], "intent_sha": intent_sha}
            pending = c.execute("SELECT COUNT(*) FROM voice_tasks WHERE tenant=? AND state IN ('QUEUED','RUNNING')",(tenant,)).fetchone()[0]
            if pending >= MAX_PENDING_PER_TENANT:
                return {"status":"QUEUE_BACKPRESSURE","queued":False,"delivered":False,
                        "pending":pending,"limit":MAX_PENDING_PER_TENANT,
                        "retry_after_seconds":30,"automatic_retry":False}
            c.execute(
                "INSERT INTO voice_tasks(tenant,task_id,action,target,payload,intent_sha,state,created,updated) VALUES(?,?,?,?,?,?,?,?,?)",
                (tenant, task_id, action, target, canonical(payload), intent_sha, "QUEUED", now, now),
            )
            self._receipt(c, tenant, task_id, "QUEUED_DURABLE", {"intent_sha": intent_sha, "transport": "CWA_DIRECT_HTTP"})
            c.commit()
        return {"status": "QUEUED_DURABLE", "task_id": task_id, "intent_sha": intent_sha}

    def launch(self, tenant: str, task_id: str) -> dict:
        group_id = "vg_" + task_id
        with self.store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            task = c.execute("SELECT * FROM voice_tasks WHERE tenant=? AND task_id=?", (tenant, task_id)).fetchone()
            if not task:
                raise PilotError("NOT_FOUND", "Task not found.")
            if task["group_id"] and task["group_id"] != group_id:
                raise PilotError("GROUP_CONFLICT", "Task belongs to another group.")
            existing = c.execute("SELECT state FROM voice_groups WHERE tenant=? AND group_id=?", (tenant, group_id)).fetchone()
            if existing:
                return {"status": "ALREADY_LAUNCHED", "group_id": group_id, "state": existing["state"]}
            if task["state"] != "QUEUED":
                raise PilotError("TASK_UNAVAILABLE", "Task is not queued.")
            manifest = canonical({"group_id": group_id, "tasks": [{"task_id": task_id, "intent_sha": task["intent_sha"]}]})
            now = time.time()
            c.execute("INSERT INTO voice_groups VALUES(?,?,?,?,?,?,?)", (tenant, group_id, manifest, digest(manifest), "START_ARMED", now, now))
            c.execute("UPDATE voice_tasks SET group_id=?,updated=? WHERE tenant=? AND task_id=?", (group_id, now, tenant, task_id))
            c.commit()
        env = dict(os.environ)
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
        try:
            subprocess.Popen(
                [sys.executable, "-m", "pilot_mcp.live_worker", "--db", str(self.store.path), "--tenant", tenant, "--group", group_id],
                cwd=str(Path(__file__).resolve().parents[1]), env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True, close_fds=True,
            )
        except OSError as exc:
            raise PilotError("LAUNCH_UNKNOWN", "Worker start unverified; inspect the durable receipt.") from exc
        return {"status": "DISPATCH_ACCEPTED", "group_id": group_id, "delivery_confirmed": False}

    def list_tasks(self, tenant: str) -> list[dict]:
        with self.store.db() as c:
            return [dict(row) for row in c.execute("SELECT task_id,action,target,state,group_id,attempt_count,created,updated FROM voice_tasks WHERE tenant=? ORDER BY created", (tenant,))]

    def group_status(self, tenant: str, group_id: str) -> dict:
        with self.store.db() as c:
            group = c.execute("SELECT group_id,state,manifest_sha,created,updated FROM voice_groups WHERE tenant=? AND group_id=?", (tenant, group_id)).fetchone()
            if not group:
                raise PilotError("NOT_FOUND", "Group not found.")
            tasks = [dict(row) for row in c.execute("SELECT task_id,state,attempt_count,intent_sha FROM voice_tasks WHERE tenant=? AND group_id=? ORDER BY rowid", (tenant, group_id))]
            return {"group": dict(group), "tasks": tasks}

    def receipt(self, tenant: str, task_id: str) -> dict:
        with self.store.db() as c:
            row = c.execute("SELECT * FROM voice_tasks WHERE tenant=? AND task_id=?", (tenant, task_id)).fetchone()
            if not row:
                raise PilotError("NOT_FOUND", "Task not found.")
            receipts = [dict(x) for x in c.execute("SELECT phase,detail,created FROM voice_receipts WHERE tenant=? AND task_id=? ORDER BY id", (tenant, task_id))]
            return {"task": dict(row), "receipts": receipts}

    def cancel(self, tenant: str, task_id: str, approval_ref: str) -> dict:
        if not isinstance(approval_ref, str) or not approval_ref.strip():
            raise PilotError("OWNER_APPROVAL_REQUIRED", "Cancellation requires owner approval.")
        with self.store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT state FROM voice_tasks WHERE tenant=? AND task_id=?", (tenant, task_id)).fetchone()
            if not row:
                raise PilotError("NOT_FOUND", "Task not found.")
            if row["state"] != "QUEUED":
                return {"status": "NOT_CANCELLABLE", "state": row["state"], "task_id": task_id}
            c.execute("UPDATE voice_tasks SET state='CANCELLED_BY_OWNER',updated=? WHERE tenant=? AND task_id=?", (time.time(), tenant, task_id))
            self._receipt(c, tenant, task_id, "CANCELLED_BY_OWNER", {"approval_ref": approval_ref})
            c.commit()
        return {"status": "CANCELLED_BY_OWNER", "task_id": task_id}

    @staticmethod
    def _receipt(c, tenant: str, task_id: str, phase: str, detail: dict) -> None:
        c.execute("INSERT INTO voice_receipts(tenant,task_id,phase,detail,created) VALUES(?,?,?,?,?)", (tenant, task_id, phase, canonical(detail), time.time()))



def failure_diagnostics(result: dict) -> dict:
    """Preserve bounded CWA diagnostic fields; never affect task disposition."""
    detail = {}
    for key in ("status", "last_event", "error"):
        value = result.get(key)
        if isinstance(value, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{1,95}", value):
            detail["source_" + key] = value
    obs = result.get("cwa_observation")
    if not isinstance(obs, dict):
        return detail
    selected = {}
    for key in ("error_class", "error_phase", "error_request_stage", "error_diagnostic",
                "error_evidence", "readback_status", "provider_status", "error_endpoint"):
        value = obs.get(key)
        if isinstance(value, str) and len(value) <= 100 and re.fullmatch(r"[A-Za-z0-9_/.-]+", value):
            selected[key] = value
    for key in ("error_status_code", "post_http_status", "observed_final_post_count",
                "final_post_count", "sdk_worker_exit_code", "project_conversation_posts"):
        value = obs.get(key)
        if type(value) is int and -256 <= value <= 65535:
            selected[key] = value
    for key in ("confirmed", "sdk_worker_exited", "worker_result_present", "progress_present",
                "error_body_present", "sse_done"):
        value = obs.get(key)
        if type(value) is bool:
            selected[key] = value
    context = obs.get("error_context")
    if isinstance(context, dict) and context.get("schema") == "orchvoice-redacted-error-v1":
        chain = []
        raw_chain = context.get("chain")
        if isinstance(raw_chain, list):
            for item in raw_chain[:3]:
                if not isinstance(item, dict):
                    continue
                entry = {}
                for key in ("class", "label"):
                    value = item.get(key)
                    if isinstance(value, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,95}", value):
                        entry[key] = value
                if type(item.get("errno")) is int and 0 <= item["errno"] <= 65535:
                    entry["errno"] = item["errno"]
                frames = []
                raw_frames = item.get("frames")
                if isinstance(raw_frames, list):
                    for frame in raw_frames[-8:]:
                        if not isinstance(frame, dict):
                            continue
                        f, fn, line = frame.get("file"), frame.get("function"), frame.get("line")
                        if (isinstance(f, str) and re.fullmatch(r"[A-Za-z0-9_]{1,80}[.]py", f)
                                and isinstance(fn, str) and re.fullmatch(r"[A-Za-z0-9_<>]{1,80}", fn)
                                and type(line) is int and 0 < line < 1000000):
                            frames.append({"file": f, "function": fn, "line": line})
                entry["frames"] = frames
                chain.append(entry)
        selected["error_context"] = {"schema": "orchvoice-redacted-error-v1", "chain": chain}
    if selected:
        detail["cwa_diagnostics"] = selected
    return detail

def project_send_result(task: dict, result: dict) -> tuple[str, str, dict]:
    """Require the existing project baseline and POST/SSE proof, not a generic OK."""
    status = result.get("status")
    detail = {"status": status, "transport": "CWA_DIRECT_HTTP"}
    exact = (result.get("task_id") == task["task_id"]
             and result.get("action") == "send_project"
             and result.get("target_url") == task["target"])
    project = re.fullmatch(r"https://chatgpt\.com/g/(g-p-[0-9a-f]{32})/project", task["target"])
    obs = result.get("cwa_observation")
    if not isinstance(obs, dict):
        obs = {}
    cid, uid, aid = (obs.get(k) for k in ("conversation_id", "message_id", "sse_assistant_message_id"))
    ids_ok = all(isinstance(x, str) and re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", x) for x in (cid, uid, aid))
    http = obs.get("post_http_status")
    url = f"https://chatgpt.com/g/{project.group(1)}/c/{cid}" if project and ids_ok else None
    if (exact and url and status == "DONE" and result.get("last_event") == "DELIVERED"
            and result.get("delivery_verified") is True
            and result.get("durable_chat_url_verified") is True
            and result.get("verification_source") == "CWA_POST_SSE_ACK"
            and obs.get("confirmed") is True and obs.get("new_chat_id") is True
            and obs.get("verification_source") == "POST_2XX_ASSISTANT_SSE"
            and obs.get("settings_sent_verified") is True
            and type(http) is int and 200 <= http < 300
            and result.get("message_id") == uid and result.get("new_chat_url") == url):
        detail.update(project_id=project.group(1), chat_id=cid, new_chat_url=url,
                      message_id=uid, sse_assistant_message_id=aid, post_http_status=http,
                      verification_source="CWA_POST_SSE_ACK", new_chat_id_verified=True,
                      membership_verified=obs.get("membership_verified"), delivery_verified=True)
        return "DONE", "HTTP_RESULT_CONFIRMED", detail
    detail.update(failure_diagnostics(result))
    # A failed response is not evidence that the final POST was never attempted.
    if exact and status == "FAILED_NO_SIDE_EFFECT" and (
            result.get("not_submitted_proven") is True or
            result.get("last_event") == "BLOCKED_DUPLICATE"):
        detail.update(error=result.get("error"), not_submitted_proven=True)
        return "FAILED_NO_SIDE_EFFECT", "HTTP_RESULT_FAILED", detail
    if status in {"AUTH_REQUIRED", "TENANT_NOT_PROVISIONED", "REGISTRY_UNAVAILABLE",
                  "INVALID_TENANT", "INVALID_ARGUMENTS", "INVALID_TIMEOUT", "UNSUPPORTED_OPERATION"}:
        detail["not_submitted_proven"] = True
        return "FAILED_NO_SIDE_EFFECT", "HTTP_RESULT_FAILED", detail
    detail["delivery_verified"] = False
    detail["error"] = "PROJECT_CREATION_PROOF_UNVERIFIED"
    return "NEEDS_RECONCILIATION", "HTTP_RESULT_UNKNOWN", detail


def run_worker(store: Store, tenant: str, group_id: str) -> None:
    lock_path = store.path.with_name("voice-live-" + tenant + ".lock")
    with lock_path.open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            group = c.execute("SELECT * FROM voice_groups WHERE tenant=? AND group_id=?", (tenant, group_id)).fetchone()
            if not group or group["state"] != "START_ARMED":
                return
            manifest = json.loads(group["manifest"])
            c.execute("UPDATE voice_groups SET state='RUNNING',updated=? WHERE tenant=? AND group_id=?", (time.time(), tenant, group_id))
            c.commit()
        all_done = True
        for item in manifest["tasks"]:
            with store.db() as c:
                c.execute("BEGIN IMMEDIATE")
                row = c.execute("SELECT * FROM voice_tasks WHERE tenant=? AND task_id=? AND group_id=?", (tenant, item["task_id"], group_id)).fetchone()
                if not row or row["state"] != "QUEUED" or row["intent_sha"] != item["intent_sha"]:
                    all_done = False
                    c.commit()
                    break
                task = dict(row)
                c.execute("UPDATE voice_tasks SET state='RUNNING',attempt_count=attempt_count+1,updated=? WHERE tenant=? AND task_id=?", (time.time(), tenant, task["task_id"]))
                LiveQueue._receipt(c, tenant, task["task_id"], "EXECUTION_ARMED", {"intent_sha": task["intent_sha"]})
                c.commit()
            payload = json.loads(task["payload"])
            result = call(tenant, task["action"].replace("send_chat", "send").replace("send_project", "send"), {**payload, "task_id": task["task_id"]}, timeout=180)
            status = result.get("status")
            detail = {"status": status, "transport": "CWA_DIRECT_HTTP"}
            if task["action"] == "send_project":
                state, phase, detail = project_send_result(task, result)
                if state != "DONE":
                    all_done = False
            elif status in {"RENAMED", "ARCHIVED", "DONE", "COMPLETED", "OK"} or result.get("delivery_verified") is True:
                state, phase = "DONE", "HTTP_RESULT_CONFIRMED"
            elif status in {
                "BROKER_UNAVAILABLE", "EXECUTION_TIMEOUT", "RESULT_UNKNOWN",
                "NEEDS_RECONCILIATION", "DELIVERY_UNKNOWN", "ACTION_MAY_HAVE_OCCURRED",
                "SSE_INTERRUPTED", "SSE_TIMEOUT", "HTTP_RESULT_UNKNOWN",
            }:
                state, phase = "NEEDS_RECONCILIATION", "HTTP_RESULT_UNKNOWN"
                all_done = False
            else:
                state, phase = "FAILED_NO_SIDE_EFFECT", "HTTP_RESULT_FAILED"
                all_done = False
            if task["action"] != "send_project" and state != "DONE":
                detail.update(failure_diagnostics(result))
            with store.db() as c:
                c.execute("BEGIN IMMEDIATE")
                c.execute("UPDATE voice_tasks SET state=?,updated=? WHERE tenant=? AND task_id=?", (state, time.time(), tenant, task["task_id"]))
                LiveQueue._receipt(c, tenant, task["task_id"], phase, detail)
                c.commit()
            if not all_done:
                break
        with store.db() as c:
            c.execute("BEGIN IMMEDIATE")
            final = "COMPLETED" if all_done else "STOPPED_NEEDS_REVIEW"
            c.execute("UPDATE voice_groups SET state=?,updated=? WHERE tenant=? AND group_id=?", (final, time.time(), tenant, group_id))
            c.commit()
