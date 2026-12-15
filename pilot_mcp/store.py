"""Tenant-scoped durable project state. No ChatGPT credentials are stored."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import unicodedata
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS users (
 tenant TEXT PRIMARY KEY NOT NULL,
 email TEXT NOT NULL,
 created REAL NOT NULL,
 last_seen REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS project_bindings (
 tenant TEXT NOT NULL,
 binding_id TEXT NOT NULL,
 project_name TEXT NOT NULL,
 project_name_key TEXT NOT NULL,
 library_root TEXT NOT NULL,
 chatgpt_project_id TEXT,
 space_id TEXT,
 verification_ref TEXT NOT NULL,
 verified_at REAL NOT NULL,
 created REAL NOT NULL,
 updated REAL NOT NULL,
 PRIMARY KEY(tenant,binding_id),
 UNIQUE(tenant,project_name_key),
 UNIQUE(tenant,library_root)
);
CREATE UNIQUE INDEX IF NOT EXISTS project_bindings_chatgpt_id
 ON project_bindings(tenant,chatgpt_project_id) WHERE chatgpt_project_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS projects (
 tenant TEXT NOT NULL, project_id TEXT NOT NULL, slug TEXT NOT NULL,
 description TEXT NOT NULL, created REAL NOT NULL,
 PRIMARY KEY(tenant,project_id), UNIQUE(tenant,slug)
);
CREATE TABLE IF NOT EXISTS branches (
 tenant TEXT NOT NULL, project_id TEXT NOT NULL, branch_id TEXT NOT NULL,
 purpose TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'ACTIVE', created REAL NOT NULL,
 PRIMARY KEY(tenant,project_id,branch_id),
 FOREIGN KEY(tenant,project_id) REFERENCES projects(tenant,project_id)
);
CREATE TABLE IF NOT EXISTS events (
 seq INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT NOT NULL,
 project_id TEXT NOT NULL, branch_id TEXT, kind TEXT NOT NULL,
 body TEXT NOT NULL, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS project_tasks (
 tenant TEXT NOT NULL, project_id TEXT NOT NULL, task_id TEXT NOT NULL,
 branch_id TEXT NOT NULL, instruction TEXT NOT NULL, intent_sha TEXT NOT NULL,
 state TEXT NOT NULL, created REAL NOT NULL, completed REAL,
 PRIMARY KEY(tenant,project_id,task_id), UNIQUE(tenant,project_id,intent_sha),
 FOREIGN KEY(tenant,project_id,branch_id) REFERENCES branches(tenant,project_id,branch_id)
);
CREATE TABLE IF NOT EXISTS voice_settings (
 tenant TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0,
 created REAL NOT NULL, updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS voice_tasks (
 tenant TEXT NOT NULL, task_id TEXT NOT NULL, action TEXT NOT NULL,
 target TEXT NOT NULL, payload TEXT NOT NULL, intent_sha TEXT NOT NULL,
 state TEXT NOT NULL, group_id TEXT, attempt_count INTEGER NOT NULL DEFAULT 0,
 created REAL NOT NULL, updated REAL NOT NULL,
 PRIMARY KEY(tenant,task_id), UNIQUE(tenant,intent_sha)
);
CREATE TABLE IF NOT EXISTS voice_groups (
 tenant TEXT NOT NULL, group_id TEXT NOT NULL, manifest TEXT NOT NULL,
 manifest_sha TEXT NOT NULL, state TEXT NOT NULL, created REAL NOT NULL,
 updated REAL NOT NULL, PRIMARY KEY(tenant,group_id)
);
CREATE TABLE IF NOT EXISTS voice_receipts (
 id INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT NOT NULL,
 task_id TEXT NOT NULL, phase TEXT NOT NULL, detail TEXT NOT NULL, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS mock_effects (
 tenant TEXT NOT NULL, task_id TEXT NOT NULL, effect TEXT NOT NULL,
 created REAL NOT NULL, PRIMARY KEY(tenant,task_id)
);
CREATE TABLE IF NOT EXISTS provider_limits (
 provider TEXT PRIMARY KEY, next_allowed REAL NOT NULL DEFAULT 0,
 cooldown_until REAL NOT NULL DEFAULT 0, strikes INTEGER NOT NULL DEFAULT 0
);
PRAGMA user_version=1;
"""

class PilotError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def canonical_project_name(value: str) -> str:
    if not isinstance(value, str):
        raise PilotError("INVALID_PROJECT_NAME", "A project name is required.")
    name = " ".join(unicodedata.normalize("NFKC", value).split())
    if not name or len(name) > 200 or any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise PilotError("INVALID_PROJECT_NAME", "Project name must contain 1–200 printable characters.")
    return name


def project_name_key(value: str) -> str:
    return canonical_project_name(value).casefold()


def canonical_library_root(value: str) -> str:
    if not isinstance(value, str):
        raise PilotError("INVALID_LIBRARY_ROOT", "A verified absolute Library root is required.")
    root = value.strip()
    parts = root.split("/")
    if (not root.startswith("/") or "\\" in root or len(root) > 512
            or any(part in (".", "..") for part in parts)
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in root)):
        raise PilotError("INVALID_LIBRARY_ROOT", "Library root must be a safe absolute folder path.")
    segments = [part for part in parts if part]
    if not segments:
        raise PilotError("INVALID_LIBRARY_ROOT", "The Library root cannot be the entire Library.")
    return "/" + "/".join(segments) + "/"


@dataclass(frozen=True)
class Principal:
    subject: str
    email: str
    expires_at: float
    audience: str
    email_verified: bool = True

    @property
    def tenant(self) -> str:
        return "t_" + hashlib.sha256(("google:" + self.subject).encode()).hexdigest()[:32]

def authorize(principal: Principal | None, policy: dict, now: float | None = None) -> Principal:
    now = time.time() if now is None else now
    if principal is None:
        raise PilotError("AUTH_REQUIRED", "Connect Google OAuth to use private project state. ChatGPT authorization is not required.")
    if principal.expires_at <= now:
        raise PilotError("AUTH_EXPIRED", "MCP identity authorization expired; reconnect Google.")
    if not principal.subject or not principal.email_verified or not principal.audience:
        raise PilotError("ACCESS_DENIED", "Verified Google identity is required.")
    if principal.audience != policy.get("google_client_id"):
        raise PilotError("ACCESS_DENIED", "Identity token audience mismatch.")
    email = principal.email.lower()
    if (principal.subject in policy.get("revoked_subjects", []) or
        email in [x.lower() for x in policy.get("revoked_emails", [])]):
        raise PilotError("ACCESS_REVOKED", "Pilot access revoked.")
    mode = policy.get("registration_mode", "allowlist")
    if mode not in ("allowlist", "verified_google"):
        raise PilotError("ACCESS_DENIED", "Invalid registration policy.")
    if mode == "verified_google":
        if not email.strip():
            raise PilotError("ACCESS_DENIED", "Verified Google email is required.")
    elif (principal.subject not in policy.get("allowed_subjects", []) and
          email not in [x.lower() for x in policy.get("allowed_emails", [])]):
        raise PilotError("ACCESS_DENIED", "Google identity is not in the private pilot allowlist.")
    return principal

class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def db(self):
        c = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA busy_timeout=15000")
        c.execute("PRAGMA journal_mode=WAL")
        try:
            yield c
            if c.in_transaction:
                c.commit()
        except BaseException:
            if c.in_transaction:
                c.rollback()
            raise
        finally:
            c.close()

    def record_user(self, principal: Principal) -> None:
        # The caller must pass a principal already validated by authorize().
        now = time.time()
        with self.db() as c:
            c.execute(
                "INSERT INTO users(tenant,email,created,last_seen) VALUES(?,?,?,?) "
                "ON CONFLICT(tenant) DO UPDATE SET "
                "email=excluded.email,last_seen=MAX(users.last_seen,excluded.last_seen)",
                (principal.tenant, principal.email.lower(), now, now),
            )

    def bind_project(self, tenant: str, project_name: str, library_root: str,
                     chatgpt_project_id: str | None = None, space_id: str | None = None,
                     verification_ref: str = "") -> dict:
        name = canonical_project_name(project_name)
        name_key = name.casefold()
        root = canonical_library_root(library_root)
        if chatgpt_project_id is not None and (
                not isinstance(chatgpt_project_id, str)
                or not re.fullmatch(r"g-p-[0-9a-f]{32}", chatgpt_project_id)):
            raise PilotError("INVALID_PROJECT_ID", "ChatGPT Project ID must be an exact g-p identifier.")
        if space_id is not None and (
                not isinstance(space_id, str) or not space_id.strip() or len(space_id) > 512
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in space_id)):
            raise PilotError("INVALID_SPACE_ID", "Space ID must be a non-empty verified identifier.")
        if (not isinstance(verification_ref, str) or not verification_ref.strip()
                or len(verification_ref) > 2000 or "\x00" in verification_ref):
            raise PilotError("VERIFICATION_REQUIRED", "A native Library readback reference is required.")
        now = time.time()
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute(
                "SELECT * FROM project_bindings WHERE tenant=? AND project_name_key=?",
                (tenant, name_key)).fetchone()
            if row:
                if row["library_root"] != root:
                    raise PilotError("BINDING_CONFLICT", "This project name is already bound to another Library root.")
                if (chatgpt_project_id and row["chatgpt_project_id"]
                        and row["chatgpt_project_id"] != chatgpt_project_id):
                    raise PilotError("BINDING_CONFLICT", "This project name is already bound to another ChatGPT Project ID.")
                if space_id and row["space_id"] and row["space_id"] != space_id:
                    raise PilotError("BINDING_CONFLICT", "This project name is already bound to another Space ID.")
                if chatgpt_project_id:
                    other = c.execute(
                        "SELECT project_name FROM project_bindings WHERE tenant=? AND chatgpt_project_id=? AND project_name_key<>?",
                        (tenant, chatgpt_project_id, name_key)).fetchone()
                    if other:
                        raise PilotError("BINDING_CONFLICT", "ChatGPT Project ID is already bound to another project name.")
                merged_project_id = row["chatgpt_project_id"] or chatgpt_project_id
                merged_space_id = row["space_id"] or space_id
                changed = (merged_project_id != row["chatgpt_project_id"]
                           or merged_space_id != row["space_id"])
                c.execute(
                    "UPDATE project_bindings SET chatgpt_project_id=?,space_id=?,verification_ref=?,verified_at=?,updated=? WHERE tenant=? AND binding_id=?",
                    (merged_project_id, merged_space_id, verification_ref, now, now, tenant, row["binding_id"]))
                c.commit()
                return {"status": "UPDATED" if changed else "ALREADY_BOUND",
                        "binding_id": row["binding_id"], "project_name": row["project_name"],
                        "library_root": root, "chatgpt_project_id": merged_project_id,
                        "space_id": merged_space_id, "verified_at": now}
            other = c.execute(
                "SELECT project_name FROM project_bindings WHERE tenant=? AND library_root=?",
                (tenant, root)).fetchone()
            if other:
                raise PilotError("BINDING_CONFLICT", "Library root is already bound to another project name.")
            if chatgpt_project_id:
                other = c.execute(
                    "SELECT project_name FROM project_bindings WHERE tenant=? AND chatgpt_project_id=?",
                    (tenant, chatgpt_project_id)).fetchone()
                if other:
                    raise PilotError("BINDING_CONFLICT", "ChatGPT Project ID is already bound to another project name.")
            binding_id = uuid.uuid4().hex
            c.execute(
                "INSERT INTO project_bindings(tenant,binding_id,project_name,project_name_key,library_root,chatgpt_project_id,space_id,verification_ref,verified_at,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (tenant, binding_id, name, name_key, root, chatgpt_project_id, space_id,
                 verification_ref, now, now, now))
            c.commit()
        return {"status": "BOUND", "binding_id": binding_id, "project_name": name,
                "library_root": root, "chatgpt_project_id": chatgpt_project_id,
                "space_id": space_id, "verified_at": now}

    def resolve_project_binding(self, tenant: str, project_name: str) -> dict:
        name_key = project_name_key(project_name)
        with self.db() as c:
            row = c.execute(
                "SELECT binding_id,project_name,library_root,chatgpt_project_id,space_id,verification_ref,verified_at,created,updated FROM project_bindings WHERE tenant=? AND project_name_key=?",
                (tenant, name_key)).fetchone()
        if not row:
            raise PilotError("PROJECT_BINDING_NOT_FOUND", "No verified project binding exists in this tenant.")
        return dict(row)

    def refresh_project_binding_verification(self, tenant: str, binding_id: str,
                                             chatgpt_project_id: str) -> float:
        if not isinstance(binding_id, str) or not binding_id:
            raise PilotError("INVALID_BINDING_ID", "A project binding ID is required.")
        if (not isinstance(chatgpt_project_id, str)
                or not re.fullmatch(r"g-p-[0-9a-f]{32}", chatgpt_project_id)):
            raise PilotError("INVALID_PROJECT_ID", "ChatGPT Project ID must be an exact g-p identifier.")
        now = time.time()
        with self.db() as c:
            cur = c.execute(
                "UPDATE project_bindings SET verified_at=?,updated=? "
                "WHERE tenant=? AND binding_id=? AND chatgpt_project_id=?",
                (now, now, tenant, binding_id, chatgpt_project_id),
            )
            if cur.rowcount != 1:
                raise PilotError("PROJECT_BINDING_CHANGED", "The verified project binding changed during readback.")
            c.commit()
        return now

    def list_project_bindings(self, tenant: str) -> list[dict]:
        with self.db() as c:
            return [dict(row) for row in c.execute(
                "SELECT binding_id,project_name,library_root,chatgpt_project_id,space_id,verification_ref,verified_at,created,updated FROM project_bindings WHERE tenant=? ORDER BY project_name_key",
                (tenant,))]

    def create_project(self, tenant: str, slug: str, description: str) -> dict:
        if not SLUG.fullmatch(slug) or len(description) > 2000:
            raise PilotError("INVALID_INPUT", "Invalid project slug or description.")
        project_id = uuid.uuid4().hex
        now = time.time()
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                c.execute("INSERT INTO projects VALUES(?,?,?,?,?)", (tenant, project_id, slug, description, now))
            except sqlite3.IntegrityError:
                raise PilotError("ALREADY_EXISTS", "Project slug already exists in your tenant.")
            self._event(c, tenant, project_id, None, "PROJECT_CREATED", {"slug":slug})
            c.commit()
        return {"project_id":project_id,"slug":slug,"status":"CREATED"}

    def list_projects(self, tenant: str) -> list[dict]:
        with self.db() as c:
            return [dict(r) for r in c.execute(
                "SELECT project_id,slug,description,created FROM projects WHERE tenant=? ORDER BY created", (tenant,))]

    def create_branch(self, tenant: str, project_id: str, branch_id: str, purpose: str) -> dict:
        if not SLUG.fullmatch(branch_id) or not purpose.strip() or len(purpose) > 4000:
            raise PilotError("INVALID_INPUT", "Invalid branch id or purpose.")
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            self._project(c, tenant, project_id)
            try:
                c.execute("INSERT INTO branches VALUES(?,?,?,?,?,?)",
                          (tenant,project_id,branch_id,purpose,"ACTIVE",time.time()))
            except sqlite3.IntegrityError:
                raise PilotError("ALREADY_EXISTS", "Branch already exists in this project.")
            self._event(c,tenant,project_id,branch_id,"BRANCH_CREATED",{"purpose":purpose})
            c.commit()
        return {"branch_id":branch_id,"state":"ACTIVE"}

    def list_branches(self, tenant: str, project_id: str) -> list[dict]:
        with self.db() as c:
            self._project(c,tenant,project_id)
            return [dict(r) for r in c.execute(
                "SELECT branch_id,purpose,state,created FROM branches WHERE tenant=? AND project_id=? ORDER BY created",
                (tenant,project_id))]

    def handoff(self, tenant: str, project_id: str, branch_id: str, summary: str, next_step: str) -> dict:
        if not summary.strip() or not next_step.strip() or len(summary)>12000 or len(next_step)>2000:
            raise PilotError("INVALID_INPUT","Summary and one next step required.")
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            self._branch(c,tenant,project_id,branch_id)
            self._event(c,tenant,project_id,branch_id,"HANDOFF",{"summary":summary,"next_step":next_step})
            c.commit()
        return {"status":"SAVED","branch_id":branch_id,"next_step":next_step}

    def archive_branch(self, tenant: str, project_id: str, branch_id: str, approval_ref: str) -> dict:
        if not approval_ref.strip() or len(approval_ref)>500:
            raise PilotError("APPROVAL_REQUIRED","Explicit owner approval reference required.")
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            state=self._branch(c,tenant,project_id,branch_id)
            if state=="ARCHIVED":
                return {"status":"ALREADY_ARCHIVED"}
            c.execute("UPDATE branches SET state='ARCHIVED' WHERE tenant=? AND project_id=? AND branch_id=?",
                      (tenant,project_id,branch_id))
            self._event(c,tenant,project_id,branch_id,"BRANCH_ARCHIVED",{"approval_ref":approval_ref})
            c.commit()
        return {"status":"ARCHIVED"}

    def project_status(self, tenant: str, project_id: str) -> dict:
        with self.db() as c:
            p=dict(self._project(c,tenant,project_id))
            branches=self.list_branches(tenant,project_id)
            events=[dict(r) for r in c.execute(
                "SELECT branch_id,kind,body,created FROM events WHERE tenant=? AND project_id=? ORDER BY seq DESC LIMIT 30",
                (tenant,project_id))]
        return {"project":p,"branches":branches,"events":events}

    def voice_enabled(self, tenant: str) -> bool:
        with self.db() as c:
            row=c.execute("SELECT enabled FROM voice_settings WHERE tenant=?", (tenant,)).fetchone()
            return bool(row and row["enabled"])

    def set_voice(self, tenant: str, enabled: bool) -> dict:
        now=time.time()
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("INSERT INTO voice_settings VALUES(?,?,?,?) ON CONFLICT(tenant) DO UPDATE SET enabled=excluded.enabled,updated=excluded.updated",
                      (tenant,int(enabled),now,now))
            c.commit()
        return {"enabled":enabled,"chat_transport":"CWA_DIRECT_HTTP","chat_authorized":False,"voice_authorization":"TENANT_DYNAMIC"}

    def task_add(self, tenant: str, project_id: str, branch_id: str,
                 task_id: str, instruction: str) -> dict:
        if not SLUG.fullmatch(task_id) or not instruction.strip() or len(instruction)>12000:
            raise PilotError("INVALID_INPUT","Task ID and instruction are required.")
        sha=hashlib.sha256(json.dumps({"branch_id":branch_id,"instruction":instruction},
                                     sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if self._branch(c,tenant,project_id,branch_id)!="ACTIVE":
                raise PilotError("BRANCH_ARCHIVED","Cannot add tasks to an archived branch.")
            row=c.execute("SELECT intent_sha,state FROM project_tasks WHERE tenant=? AND project_id=? AND task_id=?",
                          (tenant,project_id,task_id)).fetchone()
            if row:
                if row["intent_sha"]!=sha:
                    raise PilotError("TASK_ID_CONFLICT","Task ID already records another instruction.")
                return {"status":"ALREADY_RECORDED","task_id":task_id,"state":row["state"]}
            try:
                c.execute("INSERT INTO project_tasks VALUES(?,?,?,?,?,?,?,?,?)",
                          (tenant,project_id,task_id,branch_id,instruction,sha,"OPEN",time.time(),None))
            except sqlite3.IntegrityError:
                raise PilotError("DUPLICATE_INTENT","Identical project task already recorded.")
            self._event(c,tenant,project_id,branch_id,"TASK_RECORDED",
                        {"task_id":task_id,"intent_sha":sha})
            c.commit()
        return {"status":"RECORDED_NOT_DELIVERED","task_id":task_id,"intent_sha":sha}

    def task_list(self, tenant: str, project_id: str, branch_id: str | None=None) -> list[dict]:
        with self.db() as c:
            self._project(c,tenant,project_id)
            query="SELECT task_id,branch_id,instruction,state,created,completed FROM project_tasks WHERE tenant=? AND project_id=?"
            args=[tenant,project_id]
            if branch_id is not None:
                self._branch(c,tenant,project_id,branch_id)
                query+=" AND branch_id=?"
                args.append(branch_id)
            return [dict(r) for r in c.execute(query+" ORDER BY created",args)]

    def task_complete(self, tenant: str, project_id: str, task_id: str,
                      evidence: str, next_step: str) -> dict:
        if not evidence.strip() or not next_step.strip() or len(evidence)>12000 or len(next_step)>2000:
            raise PilotError("EVIDENCE_REQUIRED","Evidence and next step required; a claim alone is not proof.")
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT branch_id,state FROM project_tasks WHERE tenant=? AND project_id=? AND task_id=?",
                          (tenant,project_id,task_id)).fetchone()
            if not row:
                raise PilotError("NOT_FOUND","Task not found in this tenant's project.")
            if row["state"]=="COMPLETED":
                return {"status":"ALREADY_COMPLETED","task_id":task_id}
            c.execute("UPDATE project_tasks SET state='COMPLETED',completed=? WHERE tenant=? AND project_id=? AND task_id=?",
                      (time.time(),tenant,project_id,task_id))
            self._event(c,tenant,project_id,row["branch_id"],"TASK_COMPLETED",
                        {"task_id":task_id,"evidence":evidence,"next_step":next_step})
            c.commit()
        return {"status":"COMPLETED_RECORDED","task_id":task_id,"next_step":next_step}

    def restore_branch(self, tenant: str, project_id: str, branch_id: str, approval_ref: str) -> dict:
        if not approval_ref.strip() or len(approval_ref)>500:
            raise PilotError("APPROVAL_REQUIRED","Explicit owner approval reference required.")
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if self._branch(c,tenant,project_id,branch_id)=="ACTIVE":
                return {"status":"ALREADY_ACTIVE"}
            c.execute("UPDATE branches SET state='ACTIVE' WHERE tenant=? AND project_id=? AND branch_id=?",
                      (tenant,project_id,branch_id))
            self._event(c,tenant,project_id,branch_id,"BRANCH_RESTORED",{"approval_ref":approval_ref})
            c.commit()
        return {"status":"RESTORED"}

    @staticmethod
    def _event(c,tenant,project_id,branch_id,kind,body):
        c.execute("INSERT INTO events(tenant,project_id,branch_id,kind,body,created) VALUES(?,?,?,?,?,?)",
                  (tenant,project_id,branch_id,kind,json.dumps(body,ensure_ascii=False),time.time()))

    @staticmethod
    def _project(c,tenant,project_id):
        row=c.execute("SELECT project_id,slug,description,created FROM projects WHERE tenant=? AND project_id=?",
                      (tenant,project_id)).fetchone()
        if not row:
            raise PilotError("NOT_FOUND","Project not found in this tenant.")
        return row

    @staticmethod
    def _branch(c,tenant,project_id,branch_id):
        row=c.execute("SELECT state FROM branches WHERE tenant=? AND project_id=? AND branch_id=?",
                      (tenant,project_id,branch_id)).fetchone()
        if not row:
            raise PilotError("NOT_FOUND","Branch not found in this tenant.")
        return row["state"]
