"""Isolated Orchestration MCP pilot. Public protocol, Google-only private identity."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

from fastmcp import FastMCP
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.auth.providers.google import GoogleProvider

from .store import PilotError, Principal, Store, authorize
from .queue import Queue

APP_VERSION="0.1.0-pilot"
RELEASE_TAG="v0.3.0"
RELEASE_COMMIT="468d677b5bd9584f451544b517778732eb51e671"
PROTOCOL_VERSION="0.5.0"
ROOT=Path(__file__).resolve().parents[1]
RELEASE=ROOT/"Orchestration"/"protocol"/"releases"/"v0.5.0"
STATE=Path(os.environ.get("PILOT_DB","/var/lib/orchestration-mcp/state.sqlite3"))
POLICY_PATH=Path(os.environ.get("PILOT_ALLOWLIST","/etc/orchestration-mcp/allowlist.json"))
GOOGLE_PATH=Path(os.environ.get("PILOT_GOOGLE_CLIENT","/etc/orchestration-mcp/google-client.json"))
PUBLIC_URL=os.environ.get("PILOT_PUBLIC_URL","https://code.tdrezerv.com/orchestration-mcp")
HELP_INTENTS=[
 "PROJECT_BOOTSTRAP","BRANCH_LIST","BRANCH_CREATE","BRANCH_RESUME",
 "BRANCH_CLOSURE_CRITERIA","BRANCH_ARCHIVE","BRANCH_RESTORE",
 "SELF_ARCHIVE_PREPARE","PROJECT_UPGRADE","VERSION_CHECK",
 "INDEPENDENT_AUDIT","HANDOFF","STATUS_READ","HELP"
]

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
    name="Orchestration MCP multiuser pilot",
    version=APP_VERSION,
    instructions=("Orchestration protocol and isolated per-user project state. "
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
            "current_project_local_protocol":"0.4.3 STABLE (unchanged)",
            "chatgpt_chat_access":"AUTH_UNSUPPORTED",
            "private_state_requires":"Google OAuth allowlisted identity",
            "google_oauth_configured":bool(GOOGLE)}

@mcp.tool
def orchestration_health() -> dict:
    """Public health: checks local storage and immutable published protocol only."""
    with store.db() as c:
        c.execute("SELECT 1").fetchone()
    return {"status":"HEALTHY","service":APP_VERSION,"database":"READY",
            "protocol":"READY" if (RELEASE/"PROTOCOL.md").is_file() else "MISSING",
            "google_oauth":"CONFIGURED" if GOOGLE else "CONFIG_REQUIRED",
            "voice_chat_transport":"AUTH_UNSUPPORTED"}

@mcp.tool
def orchestration_help() -> dict:
    """Public: list the 14 semantic intents and actual storage boundaries."""
    return {"status":"OK","intents":HELP_INTENTS,
            "state":"New server-local tenant database; not ChatGPT Project/Library",
            "client_responsibility":"Use ChatGPT native tools for ChatGPT Library/Project operations.",
            "chatgpt_authorization":"Not requested or stored."}

@mcp.tool
def orchestration_protocol_section(section: str) -> dict:
    """Public: read a section of the immutable published protocol 0.5.0."""
    allowed={p.name for p in (RELEASE/"sections").glob("*.md")}
    if section not in allowed:
        return {"status":"NOT_FOUND","available":sorted(allowed)}
    text=(RELEASE/"sections"/section).read_text(encoding="utf-8")
    return {"status":"OK","section":section,"content":text,"protocol":PROTOCOL_VERSION}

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
def project_create(slug: str, description: str="") -> dict:
    """Create a private server-side project in the caller's own tenant."""
    return guard(lambda p: store.create_project(p.tenant,slug,description))

@mcp.tool
def project_list() -> dict:
    """List only the caller's private server-side projects."""
    return guard(lambda p: {"status":"OK","projects":store.list_projects(p.tenant)})

@mcp.tool
def branch_create(project_id: str, branch_id: str, purpose: str) -> dict:
    """Create an ACTIVE branch inside an owned server-side project."""
    return guard(lambda p: store.create_branch(p.tenant,project_id,branch_id,purpose))

@mcp.tool
def branch_list(project_id: str) -> dict:
    """List branches in an owned server-side project."""
    return guard(lambda p: {"status":"OK","branches":store.list_branches(p.tenant,project_id)})

@mcp.tool
def branch_handoff(project_id: str, branch_id: str, summary: str, next_step: str) -> dict:
    """Append an immutable handoff event with exactly one next step."""
    return guard(lambda p: store.handoff(p.tenant,project_id,branch_id,summary,next_step))

@mcp.tool
def branch_archive(project_id: str, branch_id: str, approval_ref: str) -> dict:
    """Archive an owned server-side branch only with explicit approval reference."""
    return guard(lambda p: store.archive_branch(p.tenant,project_id,branch_id,approval_ref))

@mcp.tool
def branch_restore(project_id: str, branch_id: str, approval_ref: str) -> dict:
    """Restore an owned archived server-side branch with explicit approval."""
    return guard(lambda p: store.restore_branch(p.tenant,project_id,branch_id,approval_ref))

@mcp.tool
def project_task_add(project_id: str, branch_id: str, task_id: str, instruction: str) -> dict:
    """Record an immutable project task; does NOT deliver a ChatGPT message."""
    return guard(lambda p: store.task_add(p.tenant,project_id,branch_id,task_id,instruction))

@mcp.tool
def project_task_list(project_id: str, branch_id: str | None=None) -> dict:
    """List only caller-owned server-side tasks; no ChatGPT chat access."""
    return guard(lambda p: {"status":"OK","tasks":store.task_list(p.tenant,project_id,branch_id)})

@mcp.tool
def project_task_complete(project_id: str, task_id: str, evidence: str, next_step: str) -> dict:
    """Record task completion with explicit evidence and a next step."""
    return guard(lambda p: store.task_complete(p.tenant,project_id,task_id,evidence,next_step))

@mcp.tool
def project_status(project_id: str) -> dict:
    """Read owned project branches and append-only event history."""
    return guard(lambda p: {"status":"OK",**store.project_status(p.tenant,project_id),
                            "tasks":store.task_list(p.tenant,project_id)})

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
