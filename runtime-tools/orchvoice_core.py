"""Shared safety primitives for the isolated OrchVoice candidate."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import time
from typing import Any, Mapping
from urllib.parse import urlparse


BASE = Path(os.environ.get("ORCHVOICE_BASE", "/var/lib/orch-voice"))
STATE_ROOT = Path(os.environ.get("ORCHVOICE_STATE_ROOT", str(BASE / "task-state")))
LEDGER_ROOT = Path(os.environ.get("ORCHVOICE_LEDGER_ROOT", str(BASE / "intent-ledger")))
INTENT_RE = re.compile(r"^i_[a-f0-9]{48}$")
AUTOMATION_RE = re.compile(r"^(?:Automation_)?[a-f0-9]{32}$")


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()



class Deadline:
    def __init__(self, seconds: float):
        if not isinstance(seconds, (int, float)) or seconds <= 0:
            raise ValueError("Deadline must be positive")
        self.expires_at = time.monotonic() + float(seconds)

    def remaining(self, maximum: float | None = None) -> float:
        value = self.expires_at - time.monotonic()
        if value <= 0:
            raise TimeoutError("Overall operation deadline exceeded")
        return min(value, maximum) if maximum is not None else value

    def check(self, stage: str) -> None:
        try:
            self.remaining()
        except TimeoutError as exc:
            raise TimeoutError(str(exc) + " at " + stage) from exc


def stable_session_name(task_id: str, phase: str = "send") -> str:
    if not isinstance(task_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", task_id):
        raise ValueError("Invalid Task ID")
    if not isinstance(phase, str) or not re.fullmatch(r"[a-z0-9_-]{2,24}", phase):
        raise ValueError("Invalid execution phase")
    return "orch_" + sha256_bytes((task_id + ":" + phase).encode("utf-8"))[:32]



def canonical_target_identity(target_url: str) -> str:
    parsed = urlparse(target_url)
    if parsed.scheme == "https" and parsed.netloc == "chatgpt.com" and not parsed.query and not parsed.fragment:
        chat = re.fullmatch(r"/g/(g-p-[a-f0-9]{32})(?:-[a-z0-9-]+)?/c/([a-f0-9-]{16,64})", parsed.path)
        if chat:
            return "chat:" + chat.group(1) + ":" + chat.group(2)
        project = re.fullmatch(r"/g/(g-p-[a-f0-9]{32})(?:-[a-z0-9-]+)?/project/?", parsed.path)
        if project:
            return "project:" + project.group(1)
    return target_url.rstrip("/")


def operation_identity(action: str, target_url: str, instruction: str | None = None,
                       expected_marker: str | None = None, expected_title: str | None = None) -> tuple[str, str]:
    payload = {
        "action": action,
        "target_identity": canonical_target_identity(target_url),
        "instruction_sha256": sha256_bytes((instruction or "").encode("utf-8")),
        "expected_marker": expected_marker,
        "expected_title": expected_title,
    }
    payload_digest = sha256_bytes(canonical_json(payload))
    return "i_" + payload_digest[:48], payload_digest


def state_path(task_id: str) -> Path:
    return STATE_ROOT / (task_id + ".json")


def dry_run_path(task_id: str) -> Path:
    return STATE_ROOT / "dry-run" / (task_id + ".json")


def atomic_json(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def write_dry_run(task_id: str, intent_id: str, payload_sha256: str,
                  target_url: str, action: str) -> dict[str, Any]:
    path = dry_run_path(task_id)
    receipt = {
        "schema": "orchvoice-dry-run-v2",
        "task_id": task_id,
        "intent_id": intent_id,
        "payload_sha256": payload_sha256,
        "target_url": target_url,
        "action": action,
        "status": "DRY_RUN_DONE",
        "recorded_at": time.time(),
    }
    if path.exists():
        previous = json.loads(path.read_text(encoding="utf-8"))
        for key in ("intent_id", "payload_sha256", "target_url", "action"):
            if previous.get(key) != receipt[key]:
                raise RuntimeError("Dry-run receipt conflicts with requested payload or target")
        return previous
    atomic_json(path, receipt)
    return receipt


def validate_dry_run(task_id: str, intent_id: str, payload_sha256: str, target_url: str, action: str) -> bool:
    path = dry_run_path(task_id)
    if not path.exists():
        return False
    previous = json.loads(path.read_text(encoding="utf-8"))
    expected = {
        "intent_id": intent_id,
        "payload_sha256": payload_sha256,
        "target_url": target_url,
        "action": action,
        "status": "DRY_RUN_DONE",
    }
    if any(previous.get(key) != value for key, value in expected.items()):
        raise RuntimeError("Dry-run promotion rejected: intent, payload or target mismatch")
    return True


def _ledger_paths(intent_id: str) -> tuple[Path, Path]:
    if not INTENT_RE.fullmatch(intent_id):
        raise ValueError("Invalid intent ID")
    return LEDGER_ROOT / (intent_id + ".jsonl"), LEDGER_ROOT / (intent_id + ".lock")


def _ledger_events(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            item=json.loads(line)
            if isinstance(item, dict) and "event" in item and "status" not in item:
                item["status"]=item["event"]
            events.append(item)
    return events


def current_intent(intent_id: str) -> dict[str, Any] | None:
    path, _ = _ledger_paths(intent_id)
    events = _ledger_events(path)
    return events[-1] if events else None


def _append_locked(path: Path, event: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(path, 0o600)
    if event.get("action") in ("rename","archive"):
        fd=os.open(path.parent,os.O_RDONLY)
        try:os.fsync(fd)
        finally:os.close(fd)


def _prepare_no_send_proof(previous):
    """Use only the exact terminal local receipt from the new prepare classifier."""
    if previous.get("status") != "FAILED_PRE_SUBMIT" or previous.get("action") not in ("send_chat","send_project"):
        return None
    tid=previous.get("task_id")
    if not isinstance(tid,str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,64}",tid):
        return None
    try:
        path=state_path(tid)
        root=BASE/"submit-progress"
        progress=root/(tid+".json")
        log=root/(tid+".worker.jsonl")
        if any(p.is_symlink() for p in (path,log,progress)) or not path.is_file() or not log.is_file():
            return None
        raw=path.read_bytes()
        record=json.loads(raw)
        if any(record.get(k)!=previous.get(k) for k in ("task_id","intent_id","action","payload_sha256","target_url")):
            return None
        if record.get("last_event")!="FAILED_PRE_SUBMIT" or record.get("status")!="FAILED_NO_SIDE_EFFECT" or record.get("not_submitted_proven") is not True:
            return None
        obs=record.get("cwa_observation") or {}
        evidence=obs.get("error_evidence")
        diagnostic=obs.get("error_diagnostic")
        from voice_fast_submit import worker_result,safe_progress,pre_submit_proven
        worker=worker_result(log)
        if evidence=="SDK_PREPARE_FAILURE_BEFORE_FINAL_POST":
            if (obs.get("error_request_stage")!="conversation_prepare"
                    or worker.get("error_request_stage")!="conversation_prepare"
                    or diagnostic not in ("CONVERSATION_PREPARE_REJECTED","CONVERSATION_PREPARE_CREDENTIAL_MISSING","CONVERSATION_PREPARE_MESSAGE_ID_MISSING")):
                return None
        elif evidence=="SDK_RATE_FAILURE_BEFORE_FINAL_POST":
            if diagnostic=="HTTP_429_BEFORE_FINAL_POST":
                if obs.get("error_status_code")!=429 or worker.get("error_status_code")!=429:return None
            elif diagnostic=="RATE_ADMISSION_DENIED_BEFORE_FINAL_POST":
                if obs.get("error_request_stage")!="transport" or worker.get("error_request_stage")!="transport":return None
            else:return None
            if (obs.get("error_phase") not in ("send","project_preflight","client_init")
                    or worker.get("error_phase")!=obs.get("error_phase")
                    or worker.get("error_class") not in ("RequestError","HttpFailure")
                    or worker.get("error_class")!=obs.get("error_class")):return None
        else:return None
        if (worker.get("confirmed") is not False or worker.get("error_evidence")!=evidence
                or worker.get("error_diagnostic")!=diagnostic
                or (previous.get("details") or {}).get("reason")!=diagnostic
                or type(obs.get("final_post_count")) is not int or obs["final_post_count"]!=0
                or not pre_submit_proven(worker,safe_progress(progress),progress)):
            return None
        return {"schema":"orchvoice-local-pre-submit-proof-v1","previous_task_id":tid,
                "receipt_sha256":sha256_bytes(raw),"worker_log_sha256":sha256_bytes(log.read_bytes()),
                "error_evidence":evidence,"final_post_count":0}
    except (OSError,ValueError,TypeError,AttributeError):
        return None


def claim_intent(intent_id: str, task_id: str, action: str, payload_sha256: str,
                 target_url: str) -> dict[str, Any]:
    path, lock_path = _ledger_paths(intent_id)
    LEDGER_ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(LEDGER_ROOT, 0o700)
    with lock_path.open("a+") as lock:
        os.chmod(lock_path, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        events = _ledger_events(path)
        if events:
            previous = events[-1]
            if previous.get("payload_sha256") != payload_sha256 or previous.get("action") != action:
                raise RuntimeError("Intent ID collision with different payload or target")
            if previous.get("status") == "RETRY_AUTHORIZED" and previous.get("authorized_for_task_id") == task_id:
                event = {
                    "schema": "orchvoice-intent-ledger-v1", "intent_id": intent_id,
                    "task_id": task_id, "action": action, "target_url": target_url,
                    "payload_sha256": payload_sha256, "event": "CLAIMED",
                    "task_status": "RUNNING",
                    "retry_of_task_id": previous.get("task_id"), "retry_authorization_sha256": previous.get("proof_sha256"),
                    "at": time.time(),
                }
                _append_locked(path, event)
                return {"claimed": True, "status": "CLAIMED", "event": event}
            if (action in ("send_chat","send_project")
                    and previous.get("target_url")==target_url
                    and previous.get("task_id")!=task_id
                    and not any(e.get("task_id")==task_id for e in events)
                    and not state_path(task_id).exists()):
                # Only a newly admitted explicit task can use this local proof.
                # This never launches or repeats an old task or bypasses server preparation.
                proof=_prepare_no_send_proof(previous)
                if proof is not None:
                    event={"schema":"orchvoice-intent-ledger-v1","intent_id":intent_id,
                           "task_id":task_id,"action":action,"target_url":target_url,
                           "payload_sha256":payload_sha256,"event":"CLAIMED","task_status":"RUNNING",
                           "retry_of_task_id":previous["task_id"],
                           "retry_proof_sha256":sha256_bytes(canonical_json(proof)),
                           "local_pre_submit_proof":proof,"at":time.time()}
                    _append_locked(path,event)
                    return {"claimed":True,"status":"CLAIMED","event":event}
            if action == "archive":
                # Archive cleanup may be requested again; ambiguous Send retains strict deduplication.
                if (previous.get("status") in ("ARCHIVED","FAILED_PRE_SUBMIT")
                    and previous.get("task_id")!=task_id
                    and canonical_target_identity(previous.get("target_url",""))==canonical_target_identity(target_url)):
                    event = {
                        "schema": "orchvoice-intent-ledger-v1", "intent_id": intent_id,
                        "task_id": task_id, "action": action, "target_url": target_url,
                        "payload_sha256": payload_sha256, "event": "CLAIMED",
                        "task_status": "RUNNING", "retry_of_task_id": previous.get("task_id"),
                        "at": time.time(),
                    }
                    _append_locked(path, event)
                    return {"claimed": True, "status": "CLAIMED", "event": event}
            return {
                "claimed": False,
                "status": "ALREADY_RECONCILED" if previous.get("status") in ("DELIVERED", "ARCHIVED", "DELETED") else "ALREADY_CLAIMED",
                "previous": previous,
            }
        event = {
            "schema": "orchvoice-intent-ledger-v1",
            "intent_id": intent_id,
            "task_id": task_id,
            "action": action,
            "target_url": target_url,
            "payload_sha256": payload_sha256,
            "event": "CLAIMED", "task_status": "RUNNING",
            "at": time.time(),
        }
        _append_locked(path, event)
        return {"claimed": True, "status": "CLAIMED", "event": event}



def authorize_pre_submit_retry(intent_id: str, previous_task_id: str, new_task_id: str,
                               proof: Mapping[str, Any]) -> dict[str, Any]:
    path, lock_path = _ledger_paths(intent_id)
    if previous_task_id == new_task_id:
        raise ValueError("Retry must use a new unique Task ID")
    with lock_path.open("a+") as lock:
        os.chmod(lock_path, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        events = _ledger_events(path)
        if not events:
            raise RuntimeError("Intent ledger record is missing")
        previous = events[-1]
        if previous.get("task_id") != previous_task_id or previous.get("status") not in ("FAILED_PRE_SUBMIT", "DELIVERY_UNKNOWN"):
            raise RuntimeError("Retry requires FAILED_PRE_SUBMIT or independently reconciled DELIVERY_UNKNOWN")
        if previous.get("status") == "DELIVERY_UNKNOWN":
            if proof.get("http_negative_schema") == "orchvoice-http-negative-v1":
                from voice_http_negative_retry import validate
                validate(proof,previous,previous_task_id)
            else:
                confirmations = proof.get("independent_confirmations")
                if previous.get("action") not in ("send_chat", "send_project") or not isinstance(confirmations, list) or len(confirmations) != 2:
                    raise RuntimeError("Unknown delivery requires two independent send readbacks")
                targets = set()
                times = set()
                for check in confirmations:
                    if not isinstance(check, dict) or check.get("cleanup") != "PASSED":
                        raise RuntimeError("Each independent readback must have clean browser cleanup")
                    evidence = check.get("proof")
                    if not isinstance(evidence, dict) or any(evidence.get(k) != v for k,v in {
                        "status": "READBACK_CONFIRMED_NO_SUBMISSION",
                        "no_matching_message": True,
                        "exact_target_url": previous.get("target_url"),
                        "original_task_id": previous_task_id}.items()):
                        raise RuntimeError("Independent readback identity/proof mismatch")
                    if not evidence.get("readback_actor") or not evidence.get("readback_at") or not evidence.get("readback_target_id"):
                        raise RuntimeError("Independent readback provenance incomplete")
                    targets.add(evidence["readback_target_id"])
                    times.add(evidence["readback_at"])
                if len(targets) != 2 or len(times) != 2:
                    raise RuntimeError("Independent readbacks must use distinct browser targets and times")
        if previous.get("action") == "archive":
            required = {"status": "READBACK_CONFIRMED_NO_ACTION", "no_action": True}
        elif previous.get("action") in {"send_chat", "send_project"}:
            required = {"status": "READBACK_CONFIRMED_NO_SUBMISSION", "no_matching_message": True}
        else:
            raise RuntimeError("Automatic retry is not supported for this action")
        if any(proof.get(key) != value for key, value in required.items()):
            raise RuntimeError("Retry authorization requires matching read-only no-side-effect proof")
        if not proof.get("exact_target_url") or not proof.get("readback_at") or not proof.get("readback_actor"):
            raise RuntimeError("Retry authorization proof provenance is incomplete")
        if proof.get("exact_target_url") != previous.get("target_url"):
            raise RuntimeError("Readback proof target does not match original intent")
        proof_digest = sha256_bytes(canonical_json(dict(proof)))
        event = {
            "schema": "orchvoice-intent-ledger-v1",
            "intent_id": intent_id,
            "task_id": previous_task_id,
            "action": previous.get("action"),
            "target_url": previous.get("target_url"),
            "payload_sha256": previous.get("payload_sha256"),
            "event": "RETRY_AUTHORIZED", "task_status": "FAILED_NO_SIDE_EFFECT",
            "authorized_for_task_id": new_task_id,
            "proof_sha256": proof_digest,
            "proof": dict(proof),
            "at": time.time(),
        }
        _append_locked(path, event)
        return event


def update_intent(intent_id: str, task_id: str, status: str, **details: Any) -> dict[str, Any]:
    path, lock_path = _ledger_paths(intent_id)
    if not path.exists():
        raise RuntimeError("Intent ledger claim is missing")
    with lock_path.open("a+") as lock:
        os.chmod(lock_path, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        events = _ledger_events(path)
        if not events or events[-1].get("task_id") != task_id:
            raise RuntimeError("Intent ledger ownership mismatch")
        previous = events[-1]
        allowed = {
            "CLAIMED": {"SEND_MAY_HAVE_OCCURRED", "ACTION_MAY_HAVE_OCCURRED", "FAILED_PRE_SUBMIT",
                        "DELIVERY_UNKNOWN", "DELIVERED", "ARCHIVED", "DELETED"},
            "SEND_MAY_HAVE_OCCURRED": {"FAILED_PRE_SUBMIT", "DELIVERY_UNKNOWN", "DELIVERED"},
            "ACTION_MAY_HAVE_OCCURRED": {"FAILED_PRE_SUBMIT", "DELIVERY_UNKNOWN", "ARCHIVED", "DELETED"},
            "DELIVERY_UNKNOWN": {"DELIVERED"},
        }
        if previous.get("action") == "archive":
            allowed["ACTION_MAY_HAVE_OCCURRED"] = allowed["ACTION_MAY_HAVE_OCCURRED"] | {"RESULT_UNKNOWN"}
            allowed["RESULT_UNKNOWN"] = {"ARCHIVED"}
            if status=="ARCHIVED":
                armed=next((e for e in reversed(events) if e.get("task_id")==task_id and e.get("status")=="ACTION_MAY_HAVE_OCCURRED"),{})
                op=(armed.get("details") or {}).get("archive_operation")
                if op is not None:
                    bound={"task_id":task_id,"target_url":previous.get("target_url"),"payload_sha256":previous.get("payload_sha256")}
                    if (not isinstance(op,dict) or op.get("action")!="archive" or op.get("task_id")!=task_id
                        or op.get("url")!=bound["target_url"]
                        or operation_identity("archive",op["url"],None,op.get("expected_marker"),op.get("expected_title"))!=(intent_id,bound["payload_sha256"])
                        or not archive_proof_matches(details.get("proof"),bound)):
                        raise RuntimeError("ARCHIVE_REQUIRES_EXACT_POSITIVE_PROOF")
        if previous.get("action") == "rename":
            allowed = {
                "CLAIMED": {"ACTION_MAY_HAVE_OCCURRED", "FAILED_PRE_SUBMIT", "RENAMED"},
                "ACTION_MAY_HAVE_OCCURRED": {"RESULT_UNKNOWN", "RENAMED"},
                "RESULT_UNKNOWN": {"RENAMED"},
            }
            if status == "RENAMED":
                proof=details.get("proof") or {}
                armed=next((e for e in reversed(events) if e.get("status")=="ACTION_MAY_HAVE_OCCURRED"),{})
                intent=armed.get("details",{}).get("rename_operation") or armed.get("rename_operation")
                if not isinstance(intent,dict):
                    raise RuntimeError("RENAME_ARMED_OPERATION_MISSING")
                import voice_rename
                bound=voice_rename.key(intent)
                if (bound["intent_id"]!=intent_id or bound["payload_sha256"]!=previous.get("payload_sha256")
                    or bound["task_id"]!=task_id or bound["target_url"]!=previous.get("target_url")
                    or previous.get("status")=="CLAIMED" or not rename_proof_matches(proof,bound)):
                    raise RuntimeError("RENAME_REQUIRES_EXACT_POSITIVE_PROOF")
        if status not in allowed.get(previous.get("status"), set()):
            raise RuntimeError("Invalid intent ledger transition: " + str(previous.get("status")) + " -> " + str(status))
        if previous.get("status")=="DELIVERY_UNKNOWN" and status=="DELIVERED":
            required={"readback_status":"READBACK_CONFIRMED_SUBMISSION","matching_message_found":True,
                      "exact_target_url":previous.get("target_url")}
            if any(details.get(key)!=value for key,value in required.items()) or not details.get("readback_at") or not details.get("readback_actor"):
                raise RuntimeError("DELIVERY_UNKNOWN -> DELIVERED requires exact positive readback proof")
        event = {
            "schema": "orchvoice-intent-ledger-v1",
            "intent_id": intent_id,
            "task_id": task_id,
            "action": previous.get("action"),
            "target_url": previous.get("target_url"),
            "payload_sha256": previous.get("payload_sha256"),
            "event": status,
            "task_status": ("DONE" if status in ("DELIVERED", "ARCHIVED", "DELETED", "RENAMED")
                            else "FAILED_NO_SIDE_EFFECT" if status == "FAILED_PRE_SUBMIT"
                            else "NEEDS_RECONCILIATION"),
            "at": time.time(),
            "details": details,
        }
        _append_locked(path, event)
        return event


def verify_library_readback(receipt_name: str, expected: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(receipt_name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{8,180}\.json", receipt_name):
        raise ValueError("Invalid Library receipt name")
    root = BASE / "library-receipts"
    path = (root / receipt_name).resolve()
    if path.parent != root.resolve() or not path.is_file():
        raise RuntimeError("Library readback receipt missing or outside approved receipt directory")
    receipt = json.loads(path.read_text(encoding="utf-8"))
    required = {
        "status": "READBACK_CONFIRMED",
        "canonical_path": expected.get("canonical_path"),
        "library_file_id": expected.get("library_file_id"),
        "version": expected.get("version"),
        "sha256": expected.get("sha256"),
    }
    if any(receipt.get(key) != value for key, value in required.items()):
        raise RuntimeError("Library readback receipt mismatch")
    if not receipt.get("readback_at") or not receipt.get("readback_actor"):
        raise RuntimeError("Library readback provenance missing")
    return {"receipt": receipt, "receipt_sha256": sha256_bytes(path.read_bytes())}


def verify_automation_receipt(receipt_name: str, batch_id: str, manifest_sha256: str) -> dict[str, Any]:
    if not isinstance(receipt_name, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{8,180}\.json", receipt_name):
        raise ValueError("Invalid Automation receipt name")
    root = BASE / "automation-receipts"
    path = (root / receipt_name).resolve()
    if path.parent != root.resolve() or not path.is_file():
        raise RuntimeError("Native Automation handoff receipt missing")
    receipt = json.loads(path.read_text(encoding="utf-8"))
    automation_id = receipt.get("automation_id", "")
    if not AUTOMATION_RE.fullmatch(automation_id):
        raise RuntimeError("Invalid native Automation ID in receipt")
    if receipt.get("batch_id") != batch_id or receipt.get("manifest_sha256") != manifest_sha256:
        raise RuntimeError("Automation receipt does not match staged manifest")
    if receipt.get("title") != "OrchVoice batch " + batch_id:
        raise RuntimeError("Automation title does not match exact batch")
    mode = receipt.get("definition_readback_status")
    if mode == "CONFIRMED":
        if receipt.get("schedule_status") != "SCHEDULED":
            raise RuntimeError("Automation schedule was not independently read back")
        if not isinstance(receipt.get("schedule"), str) or not receipt["schedule"].strip() or receipt.get("is_enabled") is not True:
            raise RuntimeError("Saved schedule or enabled state is missing")
        prompt = receipt.get("saved_prompt")
        if not receipt.get("readback_at") or receipt.get("readback_actor") not in {"native_automation_get", "native_automation_peek"}:
            raise RuntimeError("Native Automation readback provenance missing")
        proof = "NATIVE_DEFINITION_READBACK_CONFIRMED"
    elif mode == "NOT_RUN":
        if receipt.get("creation_status") != "CREATED" or receipt.get("create_actor") != "native_automation_create":
            raise RuntimeError("Native Automation create acknowledgment missing")
        if not receipt.get("created_at"):
            raise RuntimeError("Native Automation creation time missing")
        if not isinstance(receipt.get("submitted_schedule"), str) or not receipt["submitted_schedule"].strip():
            raise RuntimeError("Automation creation schedule request missing")
        prompt = receipt.get("submitted_prompt")
        proof = "NATIVE_CREATE_ACK_RECORDED"
    else:
        raise RuntimeError("Unrecognized Automation handoff receipt mode")
    if not isinstance(prompt, str) or batch_id not in prompt or manifest_sha256 not in prompt:
        raise RuntimeError("Automation prompt does not bind exact batch and manifest")
    return {"receipt": receipt, "receipt_sha256": sha256_bytes(path.read_bytes()), "proof": proof}


def target_inventory_diff(before: Mapping[str, str], after: Mapping[str, str]) -> dict[str, Any]:
    if not isinstance(before, Mapping) or not isinstance(after, Mapping):
        raise TypeError("target inventories must be mappings")
    if any(not isinstance(k, str) or not isinstance(v, str) for k, v in before.items()):
        raise TypeError("before inventory must map string Target IDs to string URLs")
    if any(not isinstance(k, str) or not isinstance(v, str) for k, v in after.items()):
        raise TypeError("after inventory must map string Target IDs to string URLs")
    before_ids, after_ids = set(before), set(after)
    missing = sorted(before_ids - after_ids)
    new_unowned = sorted(after_ids - before_ids)
    changed = []
    for target_id in sorted(before_ids & after_ids):
        if before[target_id] != after[target_id]:
            changed.append({
                "target_id": target_id,
                "before_url_sha256": sha256_bytes(before[target_id].encode("utf-8")),
                "after_url_sha256": sha256_bytes(after[target_id].encode("utf-8")),
            })
    ids_preserved = not missing
    urls_unchanged = not changed
    drift = bool(missing or changed)
    warnings = []
    if missing:
        warnings.append("ORIGINAL_TARGET_MISSING")
    if changed:
        warnings.append("ORIGINAL_TARGET_URL_DRIFT_UNATTRIBUTED")
    if new_unowned:
        warnings.append("NEW_UNOWNED_TARGETS")
    return {
        "original_target_ids_preserved": ids_preserved,
        "original_target_urls_unchanged": urls_unchanged,
        # Preserved means the original tabs still exist; URL drift is reported separately.
        "original_targets_preserved": ids_preserved,
        "missing_original_target_ids": missing,
        "changed_original_targets": changed,
        "new_unowned_targets": new_unowned,
        "target_drift_attribution": "UNKNOWN" if drift else "NONE_OBSERVED",
        "cleanup_warnings": warnings,
    }


def cleanup_invariant(*, owned_tab_closed: bool, daemon_closed: bool,
                      target_diff: Mapping[str, Any], focus_preserved: bool,
                      focus_required: bool = True) -> str:
    original_ids_preserved = target_diff.get("original_target_ids_preserved")
    if original_ids_preserved is None:
        original_ids_preserved = target_diff.get("original_targets_preserved")
    passed = (
        owned_tab_closed and daemon_closed
        and not target_diff.get("new_unowned_targets")
        and original_ids_preserved is True
        and (focus_preserved or not focus_required)
    )
    return "PASSED" if passed else "FAILED"


def classify_legacy_receipt(receipt: Mapping[str, Any]) -> str:
    return "AFTER_SNAPSHOT_AVAILABLE" if "original_targets_after" in receipt else "UNKNOWN_MISSING_AFTER_SNAPSHOT"


TASK_STATUSES = frozenset((
    "QUEUED", "HANDED_OFF", "RUNNING", "DONE",
    "FAILED_NO_SIDE_EFFECT", "NEEDS_RECONCILIATION", "CANCELLED_BY_OWNER",
))
SUCCESS_EVENTS = frozenset(("DELIVERED", "ARCHIVED", "DELETED"))
AMBIGUOUS_EVENTS = frozenset((
    "SEND_MAY_HAVE_OCCURRED", "ACTION_MAY_HAVE_OCCURRED",
    "DELIVERY_UNKNOWN", "ARCHIVE_MAY_HAVE_OCCURRED", "RESULT_UNKNOWN",
    "SEND_ARMED", "DELETE_CONFIRMATION_ARMED", "SUBMISSION_CALL_UNKNOWN",
))


def task_event(receipt: Mapping[str, Any]) -> str:
    """Compatibly read an event from new or immutable legacy task receipts."""
    return str(receipt.get("last_event") or receipt.get("status") or "UNKNOWN")


def rename_proof_matches(proof, receipt):
    if isinstance(proof,dict) and proof.get("schema")=="orchvoice-rename-evidence-v2":
        source=proof.get("source")
        return (proof.get("verified") is True
            and ((source=="PATCH_HTTP_ACK" and type(proof.get("http_status")) is int
                  and proof["http_status"] in (200,204) and proof.get("independent_readback") is False)
                 or (source=="RECONCILE_DETAIL_GET" and proof.get("http_status")==200
                     and proof.get("independent_readback") is True))
            and proof.get("task_id")==receipt.get("task_id")
            and proof.get("payload_sha256")==receipt.get("payload_sha256")
            and proof.get("project_id")==receipt.get("project_id")
            and proof.get("chat_id")==receipt.get("chat_id")
            and proof.get("url")==receipt.get("target_url")
            and proof.get("url")==f"https://chatgpt.com/g/{proof.get('project_id')}/c/{proof.get('chat_id')}"
            and isinstance(proof.get("title"),str) and bool(proof["title"])
            and proof["title"]==receipt.get("new_title")
            and isinstance(proof.get("observed_at"),(int,float))
            and proof.get("sha256")==sha256_bytes(canonical_json({k:v for k,v in proof.items() if k!="sha256"})))
    return (isinstance(proof, dict)
            and proof.get("verified") is True and proof.get("active_list_complete") is True
            and proof.get("is_archived") is False
            and proof.get("task_id")==receipt.get("task_id")
            and proof.get("payload_sha256")==receipt.get("payload_sha256")
            and proof.get("url")==receipt.get("target_url")
            and isinstance(proof.get("project_id"),str)
            and isinstance(proof.get("chat_id"),str)
            and proof.get("url")==f"https://chatgpt.com/g/{proof['project_id']}/c/{proof['chat_id']}"
            and proof.get("title")==receipt.get("new_title",proof.get("title"))
            and isinstance(proof.get("title"),str) and bool(proof["title"])
            and proof.get("gizmo_id")==proof.get("project_id")
            and proof.get("template_id") in (None,proof.get("project_id"))
            and proof.get("sha256")==sha256_bytes(canonical_json({k:v for k,v in proof.items() if k!="sha256"})))

def archive_proof_matches(proof,receipt):
    if not isinstance(proof,dict) or proof.get("schema")!="orchvoice-archive-evidence-v2":return False
    source=proof.get("source");url=proof.get("url")
    m=re.fullmatch(r"https://chatgpt\.com/g/(g-p-[a-f0-9]{32})(?:-[a-z0-9-]+)?/c/([a-f0-9-]{16,64})",url or "")
    return (bool(m) and m.groups()==(proof.get("project_id"),proof.get("chat_id"))
        and proof.get("verified") is True and proof.get("is_archived") is True
        and ((source=="PATCH_HTTP_ACK" and type(proof.get("http_status")) is int
              and proof["http_status"] in (200,204) and proof.get("independent_readback") is False)
             or (source=="RECONCILE_DETAIL_GET" and proof.get("http_status")==200
                 and proof.get("independent_readback") is True))
        and proof.get("task_id")==receipt.get("task_id") and proof.get("payload_sha256")==receipt.get("payload_sha256")
        and url==receipt.get("target_url") and isinstance(proof.get("observed_at"),(int,float))
        and proof.get("sha256")==sha256_bytes(canonical_json({k:v for k,v in proof.items() if k!="sha256"})))

def derive_task_disposition(receipt: Mapping[str, Any], action: str) -> str:
    """Only seven task statuses. Verify evidence before treating DONE as final."""
    if receipt.get("owner_disposition") in ("SKIP", "IGNORE", "CANCELLED"):
        return "CANCELLED_BY_OWNER"
    event = task_event(receipt)
    status = receipt.get("status")
    if status == "CANCELLED_BY_OWNER" or event == "CANCELLED_BY_OWNER":
        return "CANCELLED_BY_OWNER"
    cleanup = receipt.get("cleanup_invariant") in (
        True, "PASSED", "PERSISTENT_REUSED",
    )
    if action=="rename":
        if (event=="RENAMED" and receipt.get("patch_attempt_max")==1
                and receipt.get("rename_action_armed_at")
                and rename_proof_matches(receipt.get("rename_evidence"),receipt)):
            return "DONE"
        if event in ("RENAMED","ALREADY_SET") and rename_proof_matches(receipt.get("title_readback"),receipt):
            proof=receipt["title_readback"]
            before=receipt.get("before") or {}
            count=receipt.get("patch_attempt_max")
            if (proof.get("template_id")==before.get("template_id")
                and proof.get("template_present")==before.get("template_present")
                and ((event=="ALREADY_SET" and count==0 and before.get("title")==receipt.get("new_title"))
                     or (event=="RENAMED" and count==1 and before.get("title")==receipt.get("expected_title")))):
                return "DONE"
        if receipt.get("rename_action_armed_at") or event in ("RENAMED","ALREADY_SET","RESULT_UNKNOWN","ACTION_MAY_HAVE_OCCURRED"):
            return "NEEDS_RECONCILIATION"
    if action in ("send_chat", "send_project"):
        if event == "DELIVERED" and cleanup and receipt.get("delivery_verified") is True \
                and receipt.get("durable_chat_url_verified") is True:
            return "DONE"
    elif action == "archive":
        if receipt.get("schema")=="orchvoice-http-archive-v2":
            if (event=="ARCHIVED" and receipt.get("patch_attempt_max")==1 and receipt.get("archive_action_armed_at")
                and archive_proof_matches(receipt.get("archive_evidence"),receipt)):
                return "DONE"
            if receipt.get("archive_action_armed_at") or event=="ARCHIVED":return "NEEDS_RECONCILIATION"
        # Historical archive receipts retain their original evidence rules.
        if event == "ARCHIVED" and receipt.get("not_in_active_list") is True:
            return "DONE"
        detail = receipt.get("archive_detail_readback") or {}
        if event == "ARCHIVED" and cleanup and detail.get("is_archived") is True \
                and receipt.get("archive_action_performed", True) is not False:
            return "DONE"
    elif action == "delete":
        if event == "DELETED" and cleanup:
            return "DONE"
    if event in SUCCESS_EVENTS or status == "DONE":
        return "NEEDS_RECONCILIATION"
    if event in AMBIGUOUS_EVENTS or status == "NEEDS_RECONCILIATION":
        if not (event == "FAILED_PRE_SUBMIT" and receipt.get("not_submitted_proven") is True):
            return "NEEDS_RECONCILIATION"
    if event in ("FAILED_PRE_SUBMIT", "WAITING_RETRY", "FAILED", "BLOCKED_DEPENDENCY",
                 "NOT_ATTEMPTED_PREFLIGHT", "BLOCKED_DUPLICATE", "NOT_SUBMITTED"):
        if (receipt.get("not_submitted_proven") is True or
                not receipt.get("click_attempt_started_at") and
                not receipt.get("archive_action_performed") and
                not receipt.get("delete_action_performed") and
                not receipt.get("delete_confirmation_armed_at") and
                not receipt.get("archive_action_armed_at")):
            return "FAILED_NO_SIDE_EFFECT"
        return "NEEDS_RECONCILIATION"
    if status == "FAILED_NO_SIDE_EFFECT":
        if not receipt.get("click_attempt_started_at") and not receipt.get("archive_action_performed"):
            return status
        if receipt.get("not_submitted_proven") is True:
            return status
        return "NEEDS_RECONCILIATION"
    if status == "HANDED_OFF" or event in ("HANDED_OFF", "SCHEDULED"):
        return "HANDED_OFF"
    if status == "RUNNING" or event in ("PREPARING", "CLAIMED", "STARTED",
                                       "DRY_RUN_STARTED", "RUNNING", "SEND_ONCE"):
        return "RUNNING"
    if status == "QUEUED" or event in ("QUEUED", "PENDING", "STAGED",
                                      "VALIDATED_ONLY", "DRY_RUN_DONE"):
        return "QUEUED"
    return "NEEDS_RECONCILIATION"


def record_task_event(receipt: dict[str, Any], event: str, **changes: Any) -> dict[str, Any]:
    """Write a stable task status; leave detailed stage in an event field."""
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{2,80}", event):
        raise ValueError("INVALID_TASK_EVENT")
    receipt.update(changes)
    receipt["last_event"] = event
    receipt["status"] = derive_task_disposition(receipt, str(receipt.get("action") or ""))
    receipt["status_schema"] = "orchvoice-seven-status-v1"
    return receipt


def cloudflare_challenge(title: str | None, body: str | None, url: str | None = None,
                         markers: list[str] | None = None) -> bool:
    text = ((title or "") + "\n" + (body or "")).lower()
    known = ("just a moment", "checking your browser", "verify you are human", "cf-chl-")
    if any(value in text for value in known):
        return True
    if url and "challenges.cloudflare.com" in url.lower():
        return True
    return any(isinstance(marker, str) and marker.lower().startswith("cf-chl-") for marker in (markers or []))
