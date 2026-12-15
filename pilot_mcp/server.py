"""Isolated Orchestration MCP pilot. Public protocol, Google-only private identity."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

from fastmcp import FastMCP, Context
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.auth.providers.google import GoogleProvider

from .store import PilotError, Principal, Store, authorize
from .queue import Queue
from .client_library import client_plan, catalog, INTENTS
from . import protocol_registry as registry
from .conversion import conversion_plan

APP_VERSION="0.3.0-pilot"
RELEASE_TAG="v0.3.0"
RELEASE_COMMIT="468d677b5bd9584f451544b517778732eb51e671"
PROTOCOL_VERSION="0.5.0"
ROOT=Path(__file__).resolve().parents[1]
RELEASE=ROOT/"Orchestration"/"protocol"/"releases"/"v0.5.0"
STATE=Path(os.environ.get("PILOT_DB","/var/lib/orchestration-mcp/state.sqlite3"))
POLICY_PATH=Path(os.environ.get("PILOT_ALLOWLIST","/etc/orchestration-mcp/allowlist.json"))
GOOGLE_PATH=Path(os.environ.get("PILOT_GOOGLE_CLIENT","/etc/orchestration-mcp/google-client.json"))
PUBLIC_URL=os.environ.get("PILOT_PUBLIC_URL","https://code.tdrezerv.com/orchestration-mcp")
HELP_INTENTS=list(INTENTS)

def google_credentials() -> dict | None:
    if not GOOGLE_PATH.is_file():
        return None
    data=json.loads(GOOGLE_PATH.read_text(encoding="utf-8"))
    web=data.get("web",data)
    if not web.get("client_id") or not web.get("client_secret"):
        raise RuntimeError("Google OAuth configuration incomplete")
    return web

GOOGLE=google_credentials()
AUTH=(GoogleProvider(
    client_id=GOOGLE["client_id"],client_secret=GOOGLE["client_secret"],
    base_url=PUBLIC_URL,
    resource_base_url=f"{urlsplit(PUBLIC_URL).scheme}://{urlsplit(PUBLIC_URL).netloc}",
    issuer_url=PUBLIC_URL,
    required_scopes=["openid","email"],valid_scopes=["openid","email"],
    forward_resource=False,enable_cimd=False,
) if GOOGLE else None)

mcp=FastMCP(
    name="Maestro — Orchestration MCP",
    version=APP_VERSION,
    instructions=("Maestro serves exact published STABLE versions independently of the development Library. Resolve the local pin in the target Library project, then use orchestration_protocol_get and read all inherited documents. Maestro routes project commands to native ChatGPT Library tools. When a tool returns CLIENT_ACTION_REQUIRED, continue using the available native tools in this chat; do not treat the plan as execution. Server-local state is explicitly selected with storage=server and is not Library. "
        "Google OAuth identifies the MCP user; it does not authorize ChatGPT chats. "
        "OrchVoice live chat operations are unsupported; never claim a mock is live."),
    auth=AUTH,
    mask_error_details=True,
)
store=Store(STATE)
queue=Queue(store)

def policy() -> dict:
    try:
        data=json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    except (OSError,ValueError):
        data={}
    data["google_client_id"]=GOOGLE["client_id"] if GOOGLE else "__NOT_CONFIGURED__"
    return data

def identity() -> Principal:
    token=get_access_token()
    if token is None:
        return authorize(None,policy())
    claims=token.claims or {}
    principal=Principal(
        subject=str(token.subject or ""),
        email=str(claims.get("email") or ""),
        expires_at=float(token.expires_at or 0),
        audience=str(claims.get("aud") or ""),
        email_verified=claims.get("email_verified") in (True,"true","True",1),
    )
    return authorize(principal,policy())

def guard(fn):
    try:
        p=identity()
        return fn(p)
    except PilotError as exc:
        return {"status":exc.code,"message":str(exc)}

@mcp.tool
def orchestration_version() -> dict:
    """Public: exact published source and protocol versions, no personal data."""
    return {"status":"OK","service":APP_VERSION,"source_tag":RELEASE_TAG,
            "source_commit":RELEASE_COMMIT,"source_license":"Source-available 1.0",
            "bundled_protocol":PROTOCOL_VERSION,
            "current_project_local_protocol":"Resolve in target project; never inferred by Maestro",
            "published_stable_versions":registry.releases(),
            "chatgpt_chat_access":"AUTH_UNSUPPORTED",
            "private_state_requires":"Google OAuth allowlisted identity",
            "google_oauth_configured":bool(GOOGLE)}

@mcp.tool
def orchestration_health() -> dict:
    """Public health: checks local storage and immutable published protocol only."""
    with store.db() as c:
        c.execute("SELECT 1").fetchone()
    return {"status":"HEALTHY" if registry.healthy() else "DEGRADED","service":APP_VERSION,"database":"READY",
            "protocol":"READY" if registry.healthy() else "UNAVAILABLE",
            "google_oauth":"CONFIGURED" if GOOGLE else "CONFIG_REQUIRED",
            "voice_chat_transport":"AUTH_UNSUPPORTED"}

@mcp.tool
def orchestration_help() -> dict:
    """Public: list semantic intents and actual storage boundaries."""
    return {"status":"OK","intents":HELP_INTENTS,"commands":catalog(),
            "state":"Library is canonical for existing ChatGPT projects; server mode is separate tenant SQLite.",
            "default_storage":"library","direct_library_access":False,
            "client_responsibility":"Use ChatGPT native tools for ChatGPT Library/Project operations.",
            "chatgpt_authorization":"Not requested or stored."}

@mcp.tool
def orchestration_protocol_list() -> dict:
    """List published STABLE versions; latest is not a project's pin."""
    return registry.releases()

@mcp.tool
def orchestration_protocol_get(version: str) -> dict:
    """Verify an exact STABLE release and return all inherited document IDs, SHA-256 and read order."""
    return registry.describe(version)

@mcp.tool
def orchestration_protocol_file(version: str, file: str) -> dict:
    """Read an exact logical document ID from a verified published version; no fallback."""
    return registry.read_file(version,file)

@mcp.tool
def orchestration_protocol_full(version: str) -> dict:
    """Read exact complete STABLE protocol, inheritance, sections and published templates."""
    return registry.full(version)

@mcp.tool
def orchestration_protocol_section(section: str, version: str | None=None) -> dict:
    """Read a published section. Legacy section-only calls address 0.5.0; specify version or version/file for exact historical reads."""
    if version is None and "/" in section and section.split("/",1)[0][:1].isdigit():
        version,section=section.split("/",1)
    version=PROTOCOL_VERSION if version is None else version
    if section not in ("PROTOCOL.md","PROJECT_INSTRUCTIONS_TEMPLATE.md","MANIFEST.json") and "/" not in section:
        section="sections/"+section
    return registry.read_file(version,section)

@mcp.tool
def project_convert_to_maestro(project_root: str, adopted_version: str) -> dict:
    """Prepare a client-mediated conversion with unchanged exact pin and no data migration."""
    return guard(lambda p: conversion_plan(project_root,adopted_version))

@mcp.tool
def project_convert_rollback(project_root: str, adopted_version: str) -> dict:
    """Prepare restoration of exact saved prior instructions; no project-state migration."""
    return guard(lambda p: conversion_plan(project_root,adopted_version,True))

@mcp.resource("orchestration://protocol/current",mime_type="text/markdown")
def public_protocol() -> str:
    """Published protocol 0.5.0, not the local project's 0.4.3 pin."""
    return (RELEASE/"PROTOCOL.md").read_text(encoding="utf-8")

@mcp.tool
def orchestration_whoami() -> dict:
    """Verified Google MCP identity; no ChatGPT account access."""
    return guard(lambda p: {"status":"OK","tenant":p.tenant,"email":p.email,
                             "chatgpt_authorized":False})

@mcp.tool
def context_probe(ctx: Context) -> dict:
    """Read-only diagnostic of allowlisted client metadata; no raw IDs, secrets or persistence."""
    from .context_probe import probe
    return guard(lambda p: probe(ctx.request_context.meta if ctx.request_context else None, p.tenant))

def _route(intent: str, project_id: str | None = None, branch_id: str | None = None) -> dict:
    # A project ID from a server tenant is not a verified Library path.
    root=project_id if project_id and project_id.startswith("/") else None
    return guard(lambda p: client_plan(intent,root,branch_id))

def _storage(mode: str, intent: str, project_id: str | None, branch_id: str | None, server_action):
    if mode == "library":
        return _route(intent,project_id,branch_id)
    if mode == "server":
        return guard(server_action)
    return {"status":"INVALID_STORAGE","available":["library","server"]}

@mcp.tool
def orchestration_dispatch(intent: str, project_root: str | None=None, branch_id: str | None=None, adopted_version: str | None=None) -> dict:
    """Route a protocol command to the current ChatGPT client's native Library tools. Execute the native steps in this chat; this result is not a receipt."""
    return guard(lambda p: client_plan(intent,project_root,branch_id,adopted_version))

@mcp.tool
def orchestration_tool_catalog() -> dict:
    """List all protocol commands, their tools, effects and actual execution backend."""
    return {"status":"OK","commands":catalog(),"direct_library_access":False,"default_storage":"library"}

@mcp.tool
def project_bootstrap(project_root: str | None=None) -> dict:
    """Initialize or resume a real Library project through native client operations. Resolve the current project and local adopted release."""
    return _route("PROJECT_BOOTSTRAP",project_root)

@mcp.tool
def project_create(slug: str, description: str="", storage: str="library") -> dict:
    """Create a Library project through native tools by default. Use storage=server only for a separate autonomous SQLite project."""
    return _storage(storage,"PROJECT_BOOTSTRAP",None,None,lambda p: store.create_project(p.tenant,slug,description))

@mcp.tool
def project_list(storage: str="library") -> dict:
    """List real ChatGPT Library projects using native client tools. Continue native listing on CLIENT_ACTION_REQUIRED. Explicit storage=server lists isolated SQLite projects only."""
    return _storage(storage,"PROJECT_LIST",None,None,lambda p: {"status":"OK","storage":"server","projects":store.list_projects(p.tenant)})

@mcp.tool
def branch_create(project_id: str, branch_id: str, purpose: str, storage: str="library") -> dict:
    """Create a branch in the actual Library project using native client tools; storage=server explicitly uses SQLite."""
    return _storage(storage,"BRANCH_CREATE",project_id,branch_id,lambda p: store.create_branch(p.tenant,project_id,branch_id,purpose))

@mcp.tool
def branch_list(project_id: str | None=None, storage: str="library") -> dict:
    """List actual branches in the current Library project. No server project ID is needed. Continue with native folder listing on CLIENT_ACTION_REQUIRED. storage=server requires a server project ID."""
    return _storage(storage,"BRANCH_LIST",project_id,None,lambda p: {"status":"OK","storage":"server","branches":store.list_branches(p.tenant,project_id)})

@mcp.tool
def branch_resume(project_root: str | None=None, branch_id: str | None=None) -> dict:
    """Resolve and read the real existing branch through native Library tools; return its actual handoff and next step."""
    return _route("BRANCH_RESUME",project_root,branch_id)

@mcp.tool
def branch_closure_criteria(project_root: str | None=None, branch_id: str | None=None) -> dict:
    """Read actual criteria and evidence in the Library branch. Read-only; never archives."""
    return _route("BRANCH_CLOSURE_CRITERIA",project_root,branch_id)

@mcp.tool
def branch_handoff(project_id: str, branch_id: str, summary: str, next_step: str, storage: str="library") -> dict:
    """Prepare verified Library handoff via native tools, or append a separate server event with storage=server. No chat delivery."""
    return _storage(storage,"HANDOFF",project_id,branch_id,lambda p: store.handoff(p.tenant,project_id,branch_id,summary,next_step))

@mcp.tool
def branch_archive(project_id: str, branch_id: str, approval_ref: str, storage: str="library") -> dict:
    """Archive exact authorized Library branch via native client operation and readback. Explicit storage=server archives only SQLite state."""
    return _storage(storage,"BRANCH_ARCHIVE",project_id,branch_id,lambda p: store.archive_branch(p.tenant,project_id,branch_id,approval_ref))

@mcp.tool
def branch_restore(project_id: str, branch_id: str, approval_ref: str, storage: str="library") -> dict:
    """Restore exact authorized Library branch via native client operation and readback. Explicit storage=server restores only SQLite state."""
    return _storage(storage,"BRANCH_RESTORE",project_id,branch_id,lambda p: store.restore_branch(p.tenant,project_id,branch_id,approval_ref))

@mcp.tool
def self_archive_prepare(project_root: str | None=None, branch_id: str | None=None) -> dict:
    """Prepare and verify handoff for the current chat; does not archive a chat or branch."""
    return _route("SELF_ARCHIVE_PREPARE",project_root,branch_id)

@mcp.tool
def project_upgrade(project_root: str | None=None) -> dict:
    """Route an explicitly authorized project-local upgrade to native Library tools; resolve exact target and preserve history."""
    return _route("PROJECT_UPGRADE",project_root)

@mcp.tool
def version_check(project_root: str | None=None) -> dict:
    """Check actual project-local adopted protocol versus published STABLE via native tools; read-only."""
    return _route("VERSION_CHECK",project_root)

@mcp.tool
def independent_audit(project_root: str | None=None, branch_id: str | None=None) -> dict:
    """Route a read-only audit of actual Library evidence; no new agent or automatic fixes."""
    return _route("INDEPENDENT_AUDIT",project_root,branch_id)

@mcp.tool
def status_read(project_root: str | None=None, branch_id: str | None=None) -> dict:
    """Read actual project and branch status through native Library tools; never substitutes SQLite data."""
    return _route("STATUS_READ",project_root,branch_id)

@mcp.tool
def project_task_add(project_id: str, branch_id: str, task_id: str, instruction: str) -> dict:
    """Record an immutable task only in an explicitly selected server-local project; not a Library task and no ChatGPT message delivery."""
    return guard(lambda p: store.task_add(p.tenant,project_id,branch_id,task_id,instruction))

@mcp.tool
def project_task_list(project_id: str, branch_id: str | None=None) -> dict:
    """List tasks in an explicitly selected server-local project only; not Library."""
    return guard(lambda p: {"status":"OK","storage":"server","tasks":store.task_list(p.tenant,project_id,branch_id)})

@mcp.tool
def project_task_complete(project_id: str, task_id: str, evidence: str, next_step: str) -> dict:
    """Record completion only for an explicitly selected server-local task; no Library or chat mutation."""
    return guard(lambda p: store.task_complete(p.tenant,project_id,task_id,evidence,next_step))

@mcp.tool
def project_status(project_id: str | None=None, storage: str="library") -> dict:
    """Read real project status with native Library tools by default. Explicit storage=server reads SQLite events only."""
    return _storage(storage,"STATUS_READ",project_id,None,lambda p: {"status":"OK","storage":"server",**store.project_status(p.tenant,project_id),"tasks":store.task_list(p.tenant,project_id)})

@mcp.tool
def voice_enable(enabled: bool=True) -> dict:
    """Opt into OrchVoice interface; never authorizes ChatGPT conversations."""
    return guard(lambda p: {"status":"OK",**store.set_voice(p.tenant,enabled)})

@mcp.tool
def voice_status() -> dict:
    """Return isolated tenant voice state and exact live transport blocker."""
    return guard(lambda p: {"status":"AUTH_UNSUPPORTED" if store.voice_enabled(p.tenant) else "VOICE_DISABLED",
                            "enabled":store.voice_enabled(p.tenant),
                            "chat_authorized":False,
                            "chat_transport":"UNSUPPORTED",
                            "queue":queue.list_tasks(p.tenant),
                            "message":"No supported delegated ChatGPT conversation API; Google OAuth is MCP identity only."})

@mcp.tool
def voice_connect() -> dict:
    """Explain supported identity connection vs unsupported ChatGPT chat access."""
    return guard(lambda p: {
        "status":"AUTH_UNSUPPORTED" if store.voice_enabled(p.tenant) else "VOICE_DISABLED",
        "google_identity":"VERIFIED",
        "chatgpt_chat_access":"NOT_GRANTED",
        "message":"No supported ChatGPT conversation OAuth/API integration for this pilot. "
                  "Do not enter passwords, cookies, session tokens or MFA codes.",
        "mock_adapter":"Offline isolated tests only; no live account connection."})

@mcp.tool
def voice_submit(action: str, target: str, instruction: str, owner_approval_ref: str) -> dict:
    """Fail closed: no live ChatGPT transport, no chat write is attempted."""
    return guard(lambda p: {
        "status":"AUTH_UNSUPPORTED" if store.voice_enabled(p.tenant) else "VOICE_DISABLED",
        "delivered":False,"queued":False,"action_requested":action,
        "message":"Supported delegated ChatGPT chat access is unavailable. No write or queue action performed."})

def main() -> None:
    mcp.run(transport="http",host="127.0.0.1",
            port=int(os.environ.get("PILOT_PORT","18960")),
            path=os.environ.get("PILOT_MCP_PATH","/orchestration-mcp/mcp"),
            stateless_http=True,show_banner=False)

if __name__=="__main__":
    main()
