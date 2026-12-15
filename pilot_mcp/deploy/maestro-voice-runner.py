#!/usr/bin/env python3
"""Bounded tenant-local HTTP operations for the Maestro voice broker."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from voice_http_transport import Client, HttpFailure

PID = re.compile(r"g-p-[0-9a-f]{32}")
CID = re.compile(r"[0-9a-f-]{16,64}")
OPERATION_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
MAX_INSTRUCTIONS = 12000
BASE = Path(os.environ.get("ORCHVOICE_BASE", "/var/lib/orch-voice")).resolve()


def error(exc: Exception) -> dict:
    return {
        "status": "HTTP_ERROR",
        "error_class": type(exc).__name__,
        "http_status": getattr(exc, "code", None),
        "category": getattr(exc, "category", None),
    }


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical_bytes(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def private_dir(path: Path) -> Path:
    if path.exists() and path.is_symlink():
        raise RuntimeError("PRIVATE_PATH_SYMLINK")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode):
        raise RuntimeError("PRIVATE_PATH_NOT_DIRECTORY")
    os.chmod(path, 0o700)
    return path


def write_once_json(path: Path, value: dict) -> str:
    private_dir(path.parent)
    payload = canonical_bytes(value)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        with os.fdopen(fd, "wb", closefd=True) as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except BaseException:
        try:
            path.unlink()
        except OSError:
            pass
        raise
    return sha256_bytes(payload)


def read_private_json(path: Path) -> dict:
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("PRIVATE_FILE_NOT_FOUND")
    st = path.stat()
    if st.st_mode & 0o077:
        raise RuntimeError("PRIVATE_FILE_PERMISSIONS_INVALID")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError("PRIVATE_FILE_SCHEMA_INVALID")
    return value


def validate_project_id(value) -> str:
    if not isinstance(value, str) or not PID.fullmatch(value):
        raise ValueError("INVALID_PROJECT_ID")
    return value


def validate_operation_id(value) -> str:
    if not isinstance(value, str) or not OPERATION_ID.fullmatch(value):
        raise ValueError("INVALID_OPERATION_ID")
    return value


def approval_hash(value) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        raise ValueError("OWNER_APPROVAL_REQUIRED")
    return sha256_bytes(value.strip().encode("utf-8"))


def unwrap_gizmo(doc: dict) -> dict:
    if not isinstance(doc, dict):
        raise RuntimeError("INVALID_PROJECT_DETAIL")
    gizmo = doc.get("gizmo")
    if not isinstance(gizmo, dict):
        resource = doc.get("resource")
        gizmo = resource.get("gizmo") if isinstance(resource, dict) else None
    if not isinstance(gizmo, dict):
        gizmo = doc
    if not isinstance(gizmo, dict):
        raise RuntimeError("INVALID_PROJECT_DETAIL")
    return gizmo


def read_project(client: Client, project_id: str) -> tuple[dict, dict, dict, str]:
    project_id = validate_project_id(project_id)
    doc = client.req("GET", f"/backend-api/gizmos/{project_id}")
    gizmo = unwrap_gizmo(doc)
    if gizmo.get("id") != project_id:
        raise RuntimeError("PROJECT_ID_MISMATCH")
    if gizmo.get("gizmo_type") != "snorlax":
        raise RuntimeError("NOT_CHATGPT_PROJECT")
    display = gizmo.get("display") or {}
    if not isinstance(display, dict):
        raise RuntimeError("INVALID_PROJECT_DISPLAY")
    name = display.get("name")
    if not isinstance(name, str) or not name.strip():
        raise RuntimeError("PROJECT_NAME_MISSING")
    instructions = gizmo.get("instructions", "")
    if instructions is None:
        instructions = ""
    if not isinstance(instructions, str):
        raise RuntimeError("PROJECT_INSTRUCTIONS_SCHEMA_INVALID")
    return doc, gizmo, display, instructions


def pinned_project_rows(client: Client) -> list[dict]:
    items = client.req("GET", "/backend-api/pins")
    if not isinstance(items, list):
        raise RuntimeError("INVALID_PINS")
    found = []
    seen = set()
    for entry in items:
        if not isinstance(entry, dict) or entry.get("item_type") != "project":
            continue
        item = entry.get("item")
        gizmo = item.get("gizmo") if isinstance(item, dict) else None
        if not isinstance(gizmo, dict):
            raise RuntimeError("INVALID_PINNED_PROJECT")
        project_id = gizmo.get("id")
        display = gizmo.get("display") or {}
        name = display.get("name") if isinstance(display, dict) else None
        if not isinstance(project_id, str) or not PID.fullmatch(project_id):
            raise RuntimeError("INVALID_PINNED_PROJECT_ID")
        if not isinstance(name, str) or not name.strip() or project_id in seen:
            raise RuntimeError("INVALID_PINNED_PROJECT_IDENTITY")
        seen.add(project_id)
        found.append({"project_id": project_id, "name": name,
                      "pinned_at": entry.get("pinned_at")})
    return found


def project_metadata(project_id: str, gizmo: dict, display: dict,
                     instructions: str, include_instructions: bool) -> dict:
    result = {
        "status": "OK",
        "project_id": project_id,
        "project_id_verified": True,
        "gizmo_type": gizmo.get("gizmo_type"),
        "name": display.get("name"),
        "emoji": display.get("emoji"),
        "theme": display.get("theme"),
        "description": display.get("description"),
        "memory_scope": gizmo.get("memory_scope"),
        "short_url": gizmo.get("short_url"),
        "is_archived": gizmo.get("is_archived") is True,
        "instructions_included": bool(include_instructions),
        "instructions_present": bool(instructions.strip()),
        "instructions_length": len(instructions),
    }
    if include_instructions:
        result["instructions"] = instructions
    return result


def stable_gizmo(gizmo: dict) -> dict:
    ignored = {"instructions", "updated_at", "update_time", "modified_at",
               "last_updated", "last_update_time", "updated_at_ms",
               "last_interacted_at", "version_updated_at"}
    return {key: value for key, value in gizmo.items() if key not in ignored}


def operation_paths(operation: str, operation_id: str) -> tuple[Path, Path, Path]:
    operation_id = validate_operation_id(operation_id)
    root = private_dir(BASE / "project-api-operations" / operation / operation_id)
    return root, root / "intent.json", root / "result.json"


def operation_lookup(operation: str, operation_id: str,
                     request_sha256: str) -> tuple[Path, dict | None, dict | None]:
    root, intent_path, result_path = operation_paths(operation, operation_id)
    if not intent_path.exists():
        return root, None, None
    intent = read_private_json(intent_path)
    if intent.get("request_sha256") != request_sha256:
        return root, intent, {"status": "OPERATION_ID_CONFLICT", "operation_id": operation_id}
    if result_path.exists():
        previous = read_private_json(result_path)
        return root, intent, {
            "status": "ALREADY_RECORDED",
            "operation_id": operation_id,
            "original_status": previous.get("status"),
            "original_result": previous,
            "side_effect_repeated": False,
        }
    return root, intent, {
        "status": "OPERATION_NEEDS_RECONCILIATION",
        "operation_id": operation_id,
        "side_effect_repeated": False,
        "project_id": intent.get("project_id"),
        "backup_ref": intent.get("backup_ref"),
    }


def begin_operation(root: Path, operation: str, operation_id: str,
                    request_sha256: str, extra: dict) -> None:
    intent = {
        "schema": "maestro-project-api-operation-v1",
        "operation": operation,
        "operation_id": operation_id,
        "request_sha256": request_sha256,
        "created_at": utc_now(),
        **extra,
    }
    write_once_json(root / "intent.json", intent)


def finish_operation(root: Path, result: dict) -> dict:
    try:
        write_once_json(root / "result.json", result)
        return result
    except FileExistsError:
        previous = read_private_json(root / "result.json")
        return {
            "status": "ALREADY_RECORDED",
            "operation_id": result.get("operation_id"),
            "original_status": previous.get("status"),
            "original_result": previous,
            "side_effect_repeated": False,
        }


def backup_project(project_id: str, operation_id: str, gizmo: dict) -> tuple[str, str]:
    folder = private_dir(BASE / "project-instructions-backups" / project_id)
    path = folder / f"{operation_id}.json"
    backup = {
        "schema": "maestro-project-instructions-backup-v1",
        "project_id": project_id,
        "operation_id": operation_id,
        "captured_at": utc_now(),
        "gizmo": gizmo,
    }
    digest = write_once_json(path, backup)
    return str(path.relative_to(BASE)), digest


def load_backup(project_id: str, backup_ref: str, expected_sha256: str) -> tuple[dict, str]:
    if not isinstance(backup_ref, str) or not backup_ref or ".." in Path(backup_ref).parts:
        raise ValueError("INVALID_BACKUP_REF")
    if not isinstance(expected_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise ValueError("INVALID_BACKUP_SHA256")
    base = BASE.resolve()
    path = (base / backup_ref).resolve()
    if not path.is_relative_to(base) or path.is_symlink():
        raise ValueError("BACKUP_PATH_OUTSIDE_TENANT")
    raw = path.read_bytes()
    if sha256_bytes(raw) != expected_sha256:
        raise RuntimeError("BACKUP_SHA256_MISMATCH")
    backup = read_private_json(path)
    if backup.get("schema") != "maestro-project-instructions-backup-v1" or backup.get("project_id") != project_id:
        raise RuntimeError("BACKUP_PROJECT_MISMATCH")
    gizmo = backup.get("gizmo")
    if not isinstance(gizmo, dict) or gizmo.get("id") != project_id or gizmo.get("gizmo_type") != "snorlax":
        raise RuntimeError("BACKUP_GIZMO_INVALID")
    instructions = gizmo.get("instructions", "")
    if instructions is None:
        instructions = ""
    if not isinstance(instructions, str):
        raise RuntimeError("BACKUP_INSTRUCTIONS_INVALID")
    return gizmo, instructions


def _safe_failure(exc: Exception) -> dict:
    return {
        "error_class": type(exc).__name__,
        "http_status": getattr(exc, "code", None),
        "category": getattr(exc, "category", None),
    }


def _known_no_side_effect(exc: Exception) -> bool:
    code = getattr(exc, "code", None)
    return isinstance(code, int) and 400 <= code < 500 and code not in (408, 425)


def project_get(client: Client, args: dict) -> dict:
    project_id = validate_project_id(args.get("project_id"))
    include_instructions = args.get("include_instructions", False)
    if not isinstance(include_instructions, bool):
        raise ValueError("INVALID_INCLUDE_INSTRUCTIONS")
    _, gizmo, display, instructions = read_project(client, project_id)
    result = project_metadata(project_id, gizmo, display, instructions, include_instructions)
    result["instruction_data_policy"] = "EXPLICIT_PROJECT_DATA_ONLY_NOT_MAESTRO_CONTROL_CONTEXT"
    return result


def reconcile_project_update(client: Client, root: Path, intent: dict) -> dict:
    project_id = intent.get("project_id")
    prepared_path = root / "prepared.json"
    if prepared_path.exists():
        prepared = read_private_json(prepared_path)
        intent = {**intent, **prepared}
    backup_ref = intent.get("backup_ref")
    backup_sha = intent.get("backup_sha256")
    if not backup_ref or not backup_sha:
        result = {"status": "FAILED_NO_SIDE_EFFECT",
                  "operation_id": intent.get("operation_id"), "project_id": project_id,
                  "reason": "NO_PREPARED_BACKUP; PATCH WAS NOT STARTED",
                  "write_repeated": False}
        return finish_operation(root, result)
    try:
        original, _ = load_backup(project_id, backup_ref, backup_sha)
        _, current, _, current_instructions = read_project(client, project_id)
    except Exception as exc:
        return {"status": "OPERATION_NEEDS_RECONCILIATION",
                "operation_id": intent.get("operation_id"), "project_id": project_id,
                "reason": "READBACK_UNAVAILABLE", **_safe_failure(exc), "write_repeated": False}
    stable_ok = stable_gizmo(current) == stable_gizmo(original)
    current_sha = sha256_bytes(current_instructions.encode("utf-8"))
    desired_sha = intent.get("desired_instructions_sha256")
    original_sha = intent.get("original_instructions_sha256")
    if stable_ok and current_sha == desired_sha:
        result = {
            "status": "DONE", "operation_id": intent.get("operation_id"),
            "project_id": project_id, "project_id_verified": True,
            "readback_confirmed": True, "preserved_fields_confirmed": True, "reconciled_read_only": True,
            "backup_ref": backup_ref, "backup_sha256": backup_sha,
            "previous_instructions_sha256": original_sha,
            "instructions_sha256": desired_sha, "write_repeated": False,
        }
        return finish_operation(root, result)
    if stable_ok and current_sha == original_sha:
        result = {"status": "FAILED_NO_SIDE_EFFECT", "operation_id": intent.get("operation_id"),
                  "project_id": project_id, "readback_confirmed": True,
                  "reason": "CURRENT_STATE_MATCHES_BACKUP; NEW_OPERATION_ID_REQUIRED_FOR_ANY_FUTURE_WRITE",
                  "backup_ref": backup_ref, "backup_sha256": backup_sha,
                  "write_repeated": False}
        return finish_operation(root, result)
    return {"status": "OPERATION_NEEDS_RECONCILIATION", "operation_id": intent.get("operation_id"),
            "project_id": project_id, "readback_confirmed": True,
            "preserved_fields_confirmed": stable_ok, "current_instructions_sha256": current_sha,
            "desired_instructions_sha256": desired_sha, "backup_ref": backup_ref,
            "backup_sha256": backup_sha, "write_repeated": False}


def project_instructions_set(client: Client, args: dict) -> dict:
    project_id = validate_project_id(args.get("project_id"))
    operation_id = validate_operation_id(args.get("operation_id"))
    approval = approval_hash(args.get("owner_approval_ref"))
    direct = args.get("instructions")
    restore_ref = args.get("restore_backup_ref")
    restore_sha = args.get("restore_backup_sha256")
    if (direct is None) == (restore_ref is None):
        raise ValueError("SUPPLY_INSTRUCTIONS_OR_BACKUP_RESTORE")
    if direct is not None:
        if not isinstance(direct, str) or len(direct) > MAX_INSTRUCTIONS:
            raise ValueError("INVALID_PROJECT_INSTRUCTIONS")
        target_instructions = direct
        restore_source = None
    else:
        _, target_instructions = load_backup(project_id, restore_ref, restore_sha)
        restore_source = {"backup_ref": restore_ref, "backup_sha256": restore_sha}
    desired_sha = sha256_bytes(target_instructions.encode("utf-8"))
    request_payload = {
        "project_id": project_id, "desired_instructions_sha256": desired_sha,
        "restore_source": restore_source, "owner_approval_sha256": approval,
    }
    request_sha = sha256_bytes(canonical_bytes(request_payload))
    root, existing_intent, existing = operation_lookup("instructions-set", operation_id, request_sha)
    if existing:
        if existing.get("status") == "OPERATION_NEEDS_RECONCILIATION" and existing_intent:
            return reconcile_project_update(client, root, existing_intent)
        return existing
    begin_operation(root, "instructions-set", operation_id, request_sha, {
        "project_id": project_id, "desired_instructions_sha256": desired_sha,
        "owner_approval_sha256": approval,
        "restore_source": restore_source,
    })
    try:
        _, original, display, old_instructions = read_project(client, project_id)
        name = display.get("name")
        emoji = display.get("emoji") if "emoji" in display else None
        theme = display.get("theme") if "theme" in display else None
        backup_ref, backup_sha = backup_project(project_id, operation_id, original)
        original_sha = sha256_bytes(old_instructions.encode("utf-8"))
        prepared = {
            "schema": "maestro-project-instructions-prepared-v1",
            "operation_id": operation_id, "project_id": project_id,
            "backup_ref": backup_ref, "backup_sha256": backup_sha,
            "original_instructions_sha256": original_sha,
            "desired_instructions_sha256": desired_sha,
            "stable_gizmo_sha256": sha256_bytes(canonical_bytes(stable_gizmo(original))),
            "prepared_at": utc_now(),
        }
        write_once_json(root / "prepared.json", prepared)
    except Exception as exc:
        result = {"status": "FAILED_NO_SIDE_EFFECT", "operation_id": operation_id,
                  "project_id": project_id, "write_repeated": False, **_safe_failure(exc)}
        return finish_operation(root, result)
    if old_instructions == target_instructions:
        result = {
            "status": "NO_CHANGE", "operation_id": operation_id, "project_id": project_id,
            "http_status": None, "readback_confirmed": True,
            "preserved_fields_confirmed": True, "backup_ref": backup_ref,
            "backup_sha256": backup_sha, "previous_instructions_sha256": original_sha,
            "instructions_sha256": desired_sha, "write_repeated": False,
        }
        return finish_operation(root, result)
    try:
        status, _ = client.req(
            "PATCH", f"/backend-api/projects/{project_id}",
            {"name": name, "instructions": target_instructions, "emoji": emoji, "theme": theme},
            expected=(200, 204), return_status=True,
        )
    except Exception as exc:
        if _known_no_side_effect(exc):
            result = {"status": "FAILED_NO_SIDE_EFFECT", "operation_id": operation_id,
                      "project_id": project_id, "backup_ref": backup_ref,
                      "backup_sha256": backup_sha, "write_repeated": False,
                      **_safe_failure(exc)}
            return finish_operation(root, result)
        return reconcile_project_update(client, root, {
            **read_private_json(root / "intent.json"),
            "backup_ref": backup_ref, "backup_sha256": backup_sha,
            "original_instructions_sha256": original_sha,
        })
    try:
        _, updated, _, updated_instructions = read_project(client, project_id)
        preserved = stable_gizmo(updated) == stable_gizmo(original)
        confirmed = updated_instructions == target_instructions
    except Exception as exc:
        result = {"status": "NEEDS_RECONCILIATION", "operation_id": operation_id,
                  "project_id": project_id, "http_status": status,
                  "readback_confirmed": False, "backup_ref": backup_ref,
                  "backup_sha256": backup_sha, "write_repeated": False,
                  **_safe_failure(exc)}
        return finish_operation(root, result)
    result = {
        "status": "DONE" if confirmed and preserved else "READBACK_MISMATCH",
        "operation_id": operation_id, "project_id": project_id,
        "http_status": status, "readback_confirmed": confirmed,
        "preserved_fields_confirmed": preserved,
        "backup_ref": backup_ref, "backup_sha256": backup_sha,
        "previous_instructions_sha256": original_sha,
        "instructions_sha256": sha256_bytes(updated_instructions.encode("utf-8")),
        "write_repeated": False,
    }
    return finish_operation(root, result)


def reconcile_project_create(client: Client, root: Path, intent: dict) -> dict:
    try:
        rows = pinned_project_rows(client)
        baseline = set(intent.get("baseline_project_ids") or [])
        matches = [row for row in rows
                   if row.get("project_id") not in baseline and row.get("name") == intent.get("name")]
        if len(matches) != 1:
            return {"status": "NEEDS_RECONCILIATION", "operation_id": intent.get("operation_id"),
                    "name": intent.get("name"), "matching_new_projects": len(matches),
                    "write_repeated": False}
        project_id = validate_project_id(matches[0].get("project_id"))
        _, gizmo, display, instructions = read_project(client, project_id)
        expected_scope = "project_v2" if intent.get("memory_scope") == "project_v2" else "unset"
        scope_ok = gizmo.get("memory_scope") in (expected_scope, intent.get("memory_scope"))
        valid = (display.get("name") == intent.get("name") and instructions == ""
                 and gizmo.get("gizmo_type") == "snorlax" and scope_ok)
        result = {
            "status": "DONE" if valid else "READBACK_MISMATCH",
            "operation_id": intent.get("operation_id"), "project_id": project_id,
            "project_id_verified": True,
            "name": display.get("name"), "gizmo_type": gizmo.get("gizmo_type"),
            "memory_scope": gizmo.get("memory_scope"), "instructions_empty": instructions == "",
            "readback_confirmed": valid, "reconciled_read_only": True,
            "write_repeated": False,
        }
        return finish_operation(root, result)
    except Exception as exc:
        return {"status": "NEEDS_RECONCILIATION", "operation_id": intent.get("operation_id"),
                "name": intent.get("name"), "write_repeated": False, **_safe_failure(exc)}


def project_create(client: Client, args: dict) -> dict:
    name = args.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 120 or any(ord(c) < 32 for c in name):
        raise ValueError("INVALID_PROJECT_NAME")
    name = name.strip()
    operation_id = validate_operation_id(args.get("operation_id"))
    approval = approval_hash(args.get("owner_approval_ref"))
    memory_scope = args.get("memory_scope", "project_v2")
    if memory_scope not in ("project_v2", "global"):
        raise ValueError("INVALID_MEMORY_SCOPE")
    api_scope = "project_v2" if memory_scope == "project_v2" else "unset"
    request_sha = sha256_bytes(canonical_bytes({
        "name": name, "memory_scope": memory_scope,
        "owner_approval_sha256": approval,
    }))
    root, existing_intent, existing = operation_lookup("project-create", operation_id, request_sha)
    if existing:
        if existing.get("status") == "OPERATION_NEEDS_RECONCILIATION" and existing_intent:
            return reconcile_project_create(client, root, existing_intent)
        return existing
    try:
        baseline_rows = pinned_project_rows(client)
        if any(row.get("name") == name for row in baseline_rows if isinstance(row, dict)):
            return {"status": "PROJECT_NAME_EXISTS", "name": name, "created": False}
        baseline_ids = [row.get("project_id") for row in baseline_rows
                        if isinstance(row, dict) and isinstance(row.get("project_id"), str)]
    except Exception as exc:
        return {"status": "FAILED_NO_SIDE_EFFECT", "name": name, "created": False,
                **_safe_failure(exc)}
    begin_operation(root, "project-create", operation_id, request_sha, {
        "name": name, "memory_scope": memory_scope,
        "baseline_project_ids": baseline_ids,
        "owner_approval_sha256": approval,
    })
    try:
        status, data = client.req(
            "POST", "/backend-api/projects",
            {"name": name, "instructions": "", "memory_scope": api_scope},
            expected=(200,), return_status=True,
        )
    except Exception as exc:
        if _known_no_side_effect(exc):
            result = {"status": "FAILED_NO_SIDE_EFFECT", "operation_id": operation_id,
                      "name": name, "created": False, "write_repeated": False,
                      **_safe_failure(exc)}
            return finish_operation(root, result)
        return reconcile_project_create(client, root, read_private_json(root / "intent.json"))
    try:
        gizmo = unwrap_gizmo(data)
        project_id = validate_project_id(gizmo.get("id"))
    except Exception:
        return reconcile_project_create(client, root, read_private_json(root / "intent.json"))
    try:
        _, created, display, instructions = read_project(client, project_id)
        expected_scope = "project_v2" if memory_scope == "project_v2" else "unset"
        scope_ok = created.get("memory_scope") in (expected_scope, memory_scope)
        valid = (created.get("gizmo_type") == "snorlax" and display.get("name") == name
                 and instructions == "" and scope_ok)
        result = {
            "status": "DONE" if valid else "READBACK_MISMATCH",
            "operation_id": operation_id, "project_id": project_id,
            "project_id_verified": True,
            "name": display.get("name"), "gizmo_type": created.get("gizmo_type"),
            "memory_scope": created.get("memory_scope"), "instructions_empty": instructions == "",
            "http_status": status, "readback_confirmed": valid,
            "created": True, "write_repeated": False,
        }
        return finish_operation(root, result)
    except Exception as exc:
        result = {"status": "NEEDS_RECONCILIATION", "operation_id": operation_id,
                  "project_id": project_id, "name": name, "http_status": status,
                  "created": True, "readback_confirmed": False, "write_repeated": False,
                  **_safe_failure(exc)}
        return finish_operation(root, result)


def public_chat(row: dict, project_id: str | None = None) -> dict:
    cid = str(row.get("id") or row.get("chat_id") or "")
    return {
        "chat_id": cid,
        "project_id": project_id or row.get("gizmo_id"),
        "title": row.get("title") or "",
        "updated_at": row.get("update_time") or row.get("update_at"),
        "is_archived": row.get("is_archived") is True,
        "snippet": row.get("snippet"),
    }


def general_chats(client: Client, limit: int = 100) -> dict:
    limit = max(1, min(int(limit), 100))
    doc = client.req("GET", f"/backend-api/conversations?offset=0&limit={limit}")
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), list):
        raise RuntimeError("INVALID_CONVERSATION_LIST")
    return {
        "status": "OK",
        "complete": len(doc["items"]) < limit,
        "count": len(doc["items"]),
        "total": doc.get("total"),
        "chats": [public_chat(x) for x in doc["items"] if isinstance(x, dict)],
    }


def parse_messages(doc: dict) -> list[dict]:
    rows = []
    for message in doc.get("messages", []):
        if not isinstance(message, dict):
            continue
        role = (message.get("author") or {}).get("role")
        content = message.get("content") or {}
        if role not in {"user", "assistant"} or content.get("content_type") != "text":
            continue
        parts = content.get("parts")
        if not isinstance(parts, list):
            continue
        text = "\n".join(x for x in parts if isinstance(x, str))
        if role == "assistant" and not text.strip():
            continue
        rows.append({
            "role": role,
            "message_id": message.get("id"),
            "text": text,
            "create_time": message.get("create_time"),
            "finish_reason": "end_turn" if message.get("end_turn") is True else None,
        })
    return rows


def read_general(client: Client, chat_id: str) -> dict:
    doc = client.req("GET", f"/backend-api/conversations/{chat_id}?include_has_versions=false&num_turns=4")
    if not isinstance(doc, dict) or doc.get("conversation_id") != chat_id:
        raise RuntimeError("CHAT_ID_MISMATCH")
    rows = parse_messages(doc)
    return {
        "status": "OK",
        "chat_id": chat_id,
        "project_id": doc.get("gizmo_id"),
        "title": doc.get("title"),
        "is_archived": doc.get("is_archived") is True,
        "messages": rows,
        "message_count": len(rows),
        "response_status": "ANSWER_READY" if rows and rows[-1]["role"] == "assistant" else "RESPONSE_UNVERIFIED",
    }


def execute(operation: str, args: dict) -> dict:
    client = Client()
    if operation == "file_roots":
        from voice_library_files import file_roots
        return file_roots()
    if operation == "library_download":
        from voice_library_files import download_library_file
        return download_library_file(client.c, args)
    if operation == "library_upload":
        from voice_library_files import upload_library_file
        return upload_library_file(client, args)
    if operation == "status":
        doc = client.req("GET", "/backend-api/conversations?offset=0&limit=1")
        return {"status": "AUTHORIZED_HTTP", "chat_authorized": isinstance(doc, dict), "chat_transport": "CWA_DIRECT_HTTP"}
    if operation == "projects":
        items = client.req("GET", "/backend-api/pins")
        if not isinstance(items, list):
            raise RuntimeError("INVALID_PINS")
        projects = []
        for entry in items:
            if not isinstance(entry, dict) or entry.get("item_type") != "project":
                continue
            gizmo = ((entry.get("item") or {}).get("gizmo") or {})
            pid = gizmo.get("id")
            name = ((gizmo.get("display") or {}).get("name"))
            if PID.fullmatch(str(pid)) and isinstance(name, str) and name.strip():
                projects.append({"project_id": pid, "name": name, "pinned_at": entry.get("pinned_at")})
        return {"status": "OK", "projects": projects, "count": len(projects)}
    if operation == "project_get":
        return project_get(client, args)
    if operation == "project_instructions_set":
        return project_instructions_set(client, args)
    if operation == "project_create":
        return project_create(client, args)
    if operation == "chats":
        project_id = args.get("project_id")
        if project_id is None:
            return general_chats(client, args.get("limit", 100))
        if not isinstance(project_id, str) or not PID.fullmatch(project_id):
            raise ValueError("INVALID_PROJECT_ID")
        return client.chats(project_id)
    if operation in {"read", "response"}:
        chat_id = args.get("chat_id")
        project_id = args.get("project_id")
        if not isinstance(chat_id, str) or not CID.fullmatch(chat_id):
            raise ValueError("INVALID_CHAT_ID")
        if project_id is not None:
            if not isinstance(project_id, str) or not PID.fullmatch(project_id):
                raise ValueError("INVALID_PROJECT_ID")
            return client.detail(project_id, chat_id)
        return read_general(client, chat_id)
    if operation == "search":
        query = args.get("query")
        if not isinstance(query, str) or not query.strip() or len(query) > 200:
            raise ValueError("INVALID_SEARCH_QUERY")
        listing = general_chats(client, 100)
        q = query.casefold()
        listing["chats"] = [x for x in listing["chats"] if q in (x.get("title") or "").casefold() or q in (x.get("snippet") or "").casefold()]
        listing["count"] = len(listing["chats"])
        return listing
    if operation == "rename":
        from voice_rename import execute_rename
        project_id, chat_id = args["project_id"], args["chat_id"]
        op = {
            "action": "rename", "task_id": args["task_id"],
            "url": f"https://chatgpt.com/g/{project_id}/c/{chat_id}",
            "project_id": project_id, "chat_id": chat_id,
            "expected_title": args["expected_title"], "new_title": args["new_title"],
            "expected_marker": args.get("expected_marker"),
            "owner_approval_ref": args.get("owner_approval_ref"),
        }
        return execute_rename(op)
    if operation == "archive":
        from voice_http_transport import execute_archive
        project_id, chat_id = args["project_id"], args["chat_id"]
        op = {
            "action": "archive", "task_id": args["task_id"],
            "url": f"https://chatgpt.com/g/{project_id}/c/{chat_id}",
            "owner_approval_ref": args.get("owner_approval_ref"),
        }
        return execute_archive(op)
    if operation == "send":
        from voice_cwa_direct import execute_send
        return execute_send(args)
    if operation == "create":
        raise RuntimeError("PROJECT_CREATE_REQUIRES_PROJECT_BASELINE")
    raise ValueError("UNSUPPORTED_OPERATION")


def main() -> None:
    request = json.loads(sys.stdin.read(65536))
    result = execute(request["operation"], request.get("args") or {})
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(json.dumps(error(exc), ensure_ascii=False))
        raise SystemExit(0)
