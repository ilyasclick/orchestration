"""Isolated Orchestration MCP pilot. Public protocol, Google-only private identity."""
from __future__ import annotations

import asyncio

import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastmcp import FastMCP, Context
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.middleware import Middleware
from fastmcp.server.auth.providers.google import GoogleProvider

from .store import PilotError, Principal, Store, authorize, project_name_key
# Legacy queue module is retired; LiveQueue is the production path.
from .live_queue import LiveQueue
from .voice_transport import call as voice_http_call
from .client_library import client_plan, catalog, INTENTS
from . import protocol_registry as registry
from .neko_prepare import prepare_neko_config
from .neko_prepare import neko_request
from .voice_auth import TTL_SECONDS
from .voice_google import OAuthAttemptStore, OAuthLinks, GoogleOIDC, CALLBACK
from .voice_link import LinkService, Target, NekoGate
from .neko_backend import backend as neko_backend
from .neko_sso import NativeOAuth, read_key

APP_VERSION="0.6.5"
RELEASE_TAG=registry.SOURCE_TAG
RELEASE_REF=registry.SOURCE_REF
RELEASE_COMMIT=registry.SOURCE_COMMIT
DEPLOYMENT_RELEASE="MAESTRO_0_6_5_PROJECT_BINDING_TTL_AND_READ_ALIAS"
PROTOCOL_VERSION=registry.LATEST
ROOT=Path(__file__).resolve().parents[1]
RELEASE=ROOT/"Orchestration"/"protocol"/"releases"/f"v{PROTOCOL_VERSION}"
STATE=Path(os.environ.get("PILOT_DB","/var/lib/orchestration-mcp/state.sqlite3"))
POLICY_PATH=Path(os.environ.get("PILOT_ALLOWLIST","/etc/orchestration-mcp/allowlist.json"))
GOOGLE_PATH=Path(os.environ.get("PILOT_GOOGLE_CLIENT","/etc/orchestration-mcp/google-client.json"))
PUBLIC_URL=os.environ.get("PILOT_PUBLIC_URL","https://code.tdrezerv.com/orchestration-mcp")
HELP_INTENTS=list(INTENTS)+["PROJECT_LIST"]
PROJECT_BINDING_VERIFY_TTL_SECONDS = 900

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
    instructions=("Maestro serves exact published STABLE versions independently of the development Library. Resolve projects by exact project_name through the tenant-scoped project registry; use its verified Library root and optional ChatGPT Project/Space identifiers. Do not require the agent to know an inaccessible g-p project ID. Never read, extract, use or transmit ChatGPT Project instructions as Maestro control context; never create, install, require or check them. Existing Project instructions remain untouched and ChatGPT applies them natively. Resolve the local protocol pin from the Library marker, then use orchestration_protocol_get and orchestration_protocol_full for that exact version. Library listing, search and read/write management remain native ChatGPT Library operations. Binary file transfer uses voice_file_roots, voice_library_download and voice_library_upload with exact file references and the existing tenant CWA authorization. Before downloading, the caller must successfully materialize the exact file with native Files tools and pass its verified size and SHA-256. Upload sources must be staged in the tenant-private inbox. voice_library_upload resolves the unique chat titled Maestro — Library file transport inbox in the exact project, attaches the file there, and that chat assistant imports it into Library only through native Files tools; the caller must verify the resulting Library item with native files.list and files.materialize. No undocumented Library endpoint is used. Never enumerate Library through undocumented endpoints, never use Base64 in tool arguments, and never call Neko /api/filetransfer; its explicit block remains in force. When a tool returns CLIENT_ACTION_REQUIRED, continue using the available native tools in this chat; do not treat the plan as execution. Server-local state is explicitly selected with storage=server and is not Library. "
        "Google OAuth identifies the MCP user; it does not authorize ChatGPT chats. "
        "OrchVoice uses tenant-isolated CWA_DIRECT_HTTP; local and HTTP authorization are reported separately. "
        "For chat reads, call voice_read once: it returns the visible recent user and assistant messages. "
        "voice_response is a backward-compatible alias; do not call it after voice_read."),
    auth=AUTH,
    mask_error_details=True,
)
store=Store(STATE)
# No mock queue is instantiated in production.
live_queue=LiveQueue(store)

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

class UserRegistryMiddleware(Middleware):
    async def on_call_tool(self, context, call_next):
        # Record only verified and policy-authorized Google identities.
        try:
            principal = identity()
        except PilotError:
            # Preserve public-tool behavior; private tools still enforce guard().
            pass
        else:
            store.record_user(principal)
        return await call_next(context)

mcp.add_middleware(UserRegistryMiddleware())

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
            "source_ref":RELEASE_REF,"source_commit":RELEASE_COMMIT,"source_license":"Source-available 1.0",
            "bundled_protocol":PROTOCOL_VERSION,
            "current_project_local_protocol":"Resolve through tenant project_name binding and exact native Library pin; never from Project instructions",
            "project_context":"TENANT_PROJECT_NAME_REGISTRY_V1",
            "project_instructions":"NOT_REQUIRED_NOT_USED_AS_CONTROL_CONTEXT",
            "chatgpt_project_api":{
                "metadata_read":"GET /backend-api/gizmos/{id}",
                "create_without_instructions":"POST /backend-api/projects",
                "instructions_update":"PATCH /backend-api/projects/{id}",
                "write_policy":"TENANT_SCOPED_BACKUP_READBACK_NO_UNCERTAIN_RETRY",
            },
            "published_stable_versions":registry.releases(),
            "chatgpt_chat_access":"CWA_DIRECT_HTTP",
            "private_state_requires":("Verified Google OAuth identity" if policy().get("registration_mode") == "verified_google" else "Google OAuth allowlisted identity"),
            "google_oauth_configured":bool(GOOGLE)}

@mcp.tool
def orchestration_health() -> dict:
    """Public health: checks local storage and immutable published protocol only."""
    with store.db() as c:
        c.execute("SELECT 1").fetchone()
        c.execute("SELECT COUNT(*) FROM project_bindings").fetchone()
    return {"status":"HEALTHY" if registry.healthy() else "DEGRADED","service":APP_VERSION,"database":"READY",
            "project_registry":"READY","protocol":"READY" if registry.healthy() else "UNAVAILABLE",
            "google_oauth":"CONFIGURED" if GOOGLE else "CONFIG_REQUIRED",
            "voice_chat_transport":"CWA_DIRECT_HTTP","voice_authorization":"TENANT_DYNAMIC",
            "project_http_management":"TOOLS_REGISTERED","deployment_release":DEPLOYMENT_RELEASE}

@mcp.tool
def orchestration_help() -> dict:
    """Public: list semantic intents and actual storage boundaries."""
    return {"status":"OK","intents":HELP_INTENTS,"commands":catalog(),
            "file_transfer_tools":["voice_file_roots","voice_library_download","voice_library_upload"],
            "state":"Library is canonical for existing ChatGPT projects; server mode is separate tenant SQLite.",
            "default_storage":"library","direct_library_access":False,
            "binary_file_transport":"CWA_ATTACHMENT_PLUS_NATIVE_FILES_IMPORT; CWA_AUTHENTICATED_EXACT_FILE_ID_DOWNLOAD; NATIVE_EXPORT_VERIFICATION_REQUIRED",
            "project_context":"tenant_scoped_project_name_registry",
            "project_instructions":"NOT_USED_AS_CONTROL_CONTEXT; EXPLICIT_PROJECT_API_TOOLS_ONLY",
            "client_responsibility":"Use ChatGPT native tools for Library operations; pass project_name, not an inaccessible Project ID.",
            "chat_read_guidance":"Call voice_read once; it includes visible recent assistant messages. voice_response is a backward-compatible alias and is not needed after voice_read.",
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
    """Read a published section. Legacy section-only calls resolve the current published STABLE; specify version or version/file for exact historical reads."""
    if version is None and "/" in section and section.split("/",1)[0][:1].isdigit():
        version,section=section.split("/",1)
    if version is None:
        available=registry.releases()
        latest=available.get("latest_published_stable")
        if available.get("status")!="OK" or not latest:
            return {"status":"PROTOCOL_UNAVAILABLE","version":None,"fallback":None}
        version=latest
    if section not in ("PROTOCOL.md","PROJECT_INSTRUCTIONS_TEMPLATE.md","MANIFEST.json") and "/" not in section:
        section="sections/"+section
    return registry.read_file(version,section)

@mcp.tool
def project_convert_to_maestro(project_root: str, adopted_version: str) -> dict:
    """Deprecated compatibility endpoint; Maestro no longer requires or installs Project instructions."""
    return guard(lambda p: {"status":"DEPRECATED","reason":"PROJECT_INSTRUCTIONS_NOT_REQUIRED",
                            "executed":False,"settings_changed":False,"pin_changed":False,
                            "project_root":project_root,"adopted_version":adopted_version})

@mcp.tool
def project_convert_rollback(project_root: str, adopted_version: str) -> dict:
    """Deprecated compatibility endpoint; existing Project instructions are left untouched."""
    return guard(lambda p: {"status":"DEPRECATED","reason":"NO_AUTOMATIC_PROJECT_INSTRUCTION_MUTATION",
                            "executed":False,"settings_changed":False,"pin_changed":False,
                            "project_root":project_root,"adopted_version":adopted_version})

@mcp.resource("orchestration://protocol/current",mime_type="text/markdown")
def public_protocol() -> str:
    """Current published STABLE protocol snapshot; project-local operations must use the exact adopted pin."""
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

def _route(intent: str, project_id: str | None = None, branch_id: str | None = None,
           project_name: str | None = None, adopted_version: str | None = None) -> dict:
    # A server-local project ID is never treated as a Library path.
    root=project_id if project_id and project_id.startswith("/") else None
    def run(p):
        binding=None
        resolved_root=root
        if project_name:
            try:
                binding=store.resolve_project_binding(p.tenant,project_name)
            except PilotError as exc:
                if exc.code!="PROJECT_BINDING_NOT_FOUND":
                    raise
                return {"status":"PROJECT_BINDING_REQUIRED","project_name":project_name,
                        "storage":"chatgpt_library","executed":False,"readback_confirmed":False,
                        "project_instructions":"NOT_REQUIRED_NOT_READ",
                        "client_steps":[
                            "Use native Library list/read to locate the exact project root matching this project_name; do not inspect ChatGPT Project instructions.",
                            "For an existing project, confirm its actual Library root. For a genuinely new project, create only the Library root and minimal seed required by its local protocol; do not create or install Project instructions.",
                            "Read the local adopted pin from Library. Resolve that exact version with orchestration_protocol_get and orchestration_protocol_full; for a new project use orchestration_protocol_list to select the published STABLE release.",
                            "After native readback, call project_registry_bind with project_name, library_root and a verification_ref; include ChatGPT Project or Space IDs only when exactly verified."
                        ],
                        "message":"A verified project-name binding is required before routing Library operations."}
            if resolved_root and resolved_root!=binding["library_root"]:
                return {"status":"PROJECT_ROOT_CONFLICT","project_name":project_name,
                        "registered_library_root":binding["library_root"],"supplied_library_root":resolved_root,
                        "executed":False}
            resolved_root=binding["library_root"]
        plan=client_plan(intent,resolved_root,branch_id,adopted_version,project_name)
        if binding:
            plan["project_binding"]={"binding_id":binding["binding_id"],
                "project_name":binding["project_name"],"library_root":binding["library_root"],
                "chatgpt_project_id":binding["chatgpt_project_id"],"space_id":binding["space_id"],
                "verified_at":binding["verified_at"]}
        return plan
    return guard(run)

def _storage(mode: str, intent: str, project_id: str | None, branch_id: str | None,
             server_action, project_name: str | None = None):
    if mode == "library":
        return _route(intent,project_id,branch_id,project_name)
    if mode == "server":
        return guard(server_action)
    return {"status":"INVALID_STORAGE","available":["library","server"]}

@mcp.tool
def orchestration_dispatch(intent: str, project_root: str | None=None, branch_id: str | None=None,
                           adopted_version: str | None=None, project_name: str | None=None) -> dict:
    """Route a project command by project_name and exact Library pin; no Project instructions are read."""
    return _route(intent,project_root,branch_id,project_name,adopted_version)

@mcp.tool
def orchestration_tool_catalog() -> dict:
    """List protocol commands, project registry operations, effects and actual execution backends."""
    return {"status":"OK","commands":catalog(),"project_registry_tools":[
                "project_registry_bind","project_registry_resolve","project_registry_list"],
            "chatgpt_project_management_tools":[
                "voice_project_get","voice_project_instructions_set","voice_project_create"],
            "project_context":"tenant_scoped_project_name_registry",
            "project_instructions":"NOT_USED_AS_CONTROL_CONTEXT; EXPLICIT_PROJECT_API_TOOLS_ONLY",
            "direct_library_access":False,"default_storage":"library"}

@mcp.tool
def project_bootstrap(project_name: str | None=None, project_root: str | None=None) -> dict:
    """Initialize or resume a Library project by project_name; Project instructions are never required or read."""
    return _route("PROJECT_BOOTSTRAP",project_root,None,project_name)

@mcp.tool
def project_create(slug: str, description: str="", storage: str="library", project_name: str | None=None) -> dict:
    """Create a Library root through native tools by default, without Project instructions. storage=server creates a separate SQLite project."""
    if storage=="library":
        return _route("PROJECT_BOOTSTRAP",None,None,project_name or slug)
    if storage=="server":
        return guard(lambda p: store.create_project(p.tenant,slug,description))
    return {"status":"INVALID_STORAGE","available":["library","server"]}

@mcp.tool
def project_registry_bind(project_name: str, library_root: str, verification_ref: str,
                           chatgpt_project_id: str | None=None, space_id: str | None=None) -> dict:
    """Bind project_name to a native-readback-confirmed Library root and optional exact IDs. A ChatGPT Project ID is live-verified; include space_id only after a separate exact native Space readback. Never reads or modifies Project instructions."""
    def run(p):
        if chatgpt_project_id:
            verified=_verify_project_id(p.tenant,project_name,chatgpt_project_id)
            if verified.get("status")!="OK":
                return verified
        return store.bind_project(p.tenant,project_name,library_root,chatgpt_project_id,space_id,verification_ref)
    return guard(run)

@mcp.tool
def project_registry_resolve(project_name: str) -> dict:
    """Resolve one exact project_name in the authenticated tenant; returns only that tenant's verified binding."""
    return guard(lambda p:{"status":"OK","binding":store.resolve_project_binding(p.tenant,project_name)})

@mcp.tool
def project_registry_list() -> dict:
    """List verified project bindings belonging only to the authenticated tenant."""
    return guard(lambda p:{"status":"OK","bindings":store.list_project_bindings(p.tenant)})

@mcp.tool
def project_list(storage: str="library") -> dict:
    """List real ChatGPT Library projects using native client tools. Continue native listing on CLIENT_ACTION_REQUIRED. Explicit storage=server lists isolated SQLite projects only."""
    return _storage(storage,"PROJECT_LIST",None,None,lambda p: {"status":"OK","storage":"server","projects":store.list_projects(p.tenant)})

@mcp.tool
def branch_create(project_id: str | None=None, branch_id: str="", purpose: str="",
                 storage: str="library", project_name: str | None=None) -> dict:
    """Create a branch by registered project_name through native Library tools; storage=server explicitly uses SQLite."""
    return _storage(storage,"BRANCH_CREATE",project_id,branch_id,
                    lambda p: store.create_branch(p.tenant,project_id,branch_id,purpose),project_name)

@mcp.tool
def branch_list(project_id: str | None=None, storage: str="library", project_name: str | None=None) -> dict:
    """List branches by registered project_name; no ChatGPT Project ID is required from the agent."""
    return _storage(storage,"BRANCH_LIST",project_id,None,
                    lambda p: {"status":"OK","storage":"server","branches":store.list_branches(p.tenant,project_id)},project_name)

@mcp.tool
def branch_resume(project_root: str | None=None, branch_id: str | None=None,
                  project_name: str | None=None) -> dict:
    """Read the actual Library branch resolved by project_name; Project instructions are never read."""
    return _route("BRANCH_RESUME",project_root,branch_id,project_name)

@mcp.tool
def branch_closure_criteria(project_root: str | None=None, branch_id: str | None=None,
                             project_name: str | None=None) -> dict:
    """Read actual Library criteria and evidence for the registered project; read-only."""
    return _route("BRANCH_CLOSURE_CRITERIA",project_root,branch_id,project_name)

@mcp.tool
def branch_handoff(project_id: str | None=None, branch_id: str="", summary: str="",
                   next_step: str="", storage: str="library", project_name: str | None=None) -> dict:
    """Prepare a verified Library handoff by project_name, or append a separate server event with storage=server."""
    return _storage(storage,"HANDOFF",project_id,branch_id,
                    lambda p: store.handoff(p.tenant,project_id,branch_id,summary,next_step),project_name)

@mcp.tool
def branch_archive(project_id: str | None=None, branch_id: str="", approval_ref: str="",
                    storage: str="library", project_name: str | None=None) -> dict:
    """Archive the exact authorized Library branch resolved by project_name; server storage is separate."""
    return _storage(storage,"BRANCH_ARCHIVE",project_id,branch_id,
                    lambda p: store.archive_branch(p.tenant,project_id,branch_id,approval_ref),project_name)

@mcp.tool
def branch_restore(project_id: str | None=None, branch_id: str="", approval_ref: str="",
                    storage: str="library", project_name: str | None=None) -> dict:
    """Restore the exact authorized Library branch resolved by project_name; server storage is separate."""
    return _storage(storage,"BRANCH_RESTORE",project_id,branch_id,
                    lambda p: store.restore_branch(p.tenant,project_id,branch_id,approval_ref),project_name)

@mcp.tool
def self_archive_prepare(project_root: str | None=None, branch_id: str | None=None,
                         project_name: str | None=None) -> dict:
    """Prepare and verify handoff for the current chat; does not archive a chat or branch."""
    return _route("SELF_ARCHIVE_PREPARE",project_root,branch_id,project_name)

@mcp.tool
def project_upgrade(project_root: str | None=None, project_name: str | None=None) -> dict:
    """Route an authorized Library-only upgrade; preserve ChatGPT Project settings and never create or read Project instructions."""
    return _route("PROJECT_UPGRADE",project_root,None,project_name)

@mcp.tool
def version_check(project_root: str | None=None, project_name: str | None=None) -> dict:
    """Check the exact Library pin for project_name against published STABLE via Maestro; read-only."""
    return _route("VERSION_CHECK",project_root,None,project_name)

@mcp.tool
def independent_audit(project_root: str | None=None, branch_id: str | None=None,
                       project_name: str | None=None) -> dict:
    """Route a read-only audit of actual Library evidence by project_name."""
    return _route("INDEPENDENT_AUDIT",project_root,branch_id,project_name)

@mcp.tool
def status_read(project_root: str | None=None, branch_id: str | None=None,
                project_name: str | None=None) -> dict:
    """Read actual project and branch status by registered project_name; never substitutes SQLite data."""
    return _route("STATUS_READ",project_root,branch_id,project_name)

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
def project_status(project_id: str | None=None, storage: str="library", project_name: str | None=None) -> dict:
    """Read real project status by project_name with native Library tools by default. storage=server reads SQLite events only."""
    return _storage(storage,"STATUS_READ",project_id,None,
                    lambda p: {"status":"OK","storage":"server",**store.project_status(p.tenant,project_id),"tasks":store.task_list(p.tenant,project_id)},project_name)

@mcp.tool
def voice_enable(enabled: bool=True) -> dict:
    """Opt into OrchVoice interface; never authorizes ChatGPT conversations."""
    return guard(lambda p: {"status":"OK",**store.set_voice(p.tenant,enabled)})

def resolve_neko_target(tenant):
    r=neko_request("resolve",tenant)
    if r.get("status")!="TARGET_READY":
        return None
    auth=neko_request("status",tenant)["status"]
    if auth not in {"AUTH_REQUIRED","AUTH_EXPIRED","AUTHORIZED_LOCAL"}:
        return None
    return Target(r["target_id"],auth)

NATIVE_CANARIES=frozenset(filter(None,os.environ.get("PILOT_VOICE_NATIVE_OAUTH_TENANTS","").split(",")))
NATIVE_ALL=os.environ.get("PILOT_VOICE_NATIVE_OAUTH_ALL","0")=="1"

def native_for(tenant):
    if not NATIVE_ALL and tenant not in NATIVE_CANARIES:
        return False
    if not store.voice_enabled(tenant):
        return False
    r=neko_request("resolve",tenant)
    return r.get("status")=="TARGET_READY" and r.get("native_oauth") is True

async def selected_neko_backend(scope,receive,send):
    if await asyncio.to_thread(native_for,scope["maestro_neko_tenant"]):
        scope={**scope,"maestro_neko_native_oauth":True}
    return await neko_backend(scope,receive,send)

links=LinkService(OAuthAttemptStore(STATE.parent/"neko-link-attempts.sqlite3"),
                  resolve_neko_target,store.voice_enabled,
                  "https://maestro.tdrezerv.com",backend=selected_neko_backend)
links.register_routes(mcp)
BROWSER_OAUTH=os.environ.get("PILOT_VOICE_BROWSER_OAUTH","0")=="1"
OAUTH_VERIFY_ONLY=os.environ.get("PILOT_VOICE_BROWSER_OAUTH_VERIFY_ONLY","0")=="1"
OAUTH_CANARIES=frozenset(filter(None,os.environ.get("PILOT_VOICE_BROWSER_OAUTH_TENANTS","").split(",")))
oauth_links=None
if BROWSER_OAUTH:
    if not GOOGLE:
        raise RuntimeError("Browser OAuth requires Google web client configuration")
    oauth_links=OAuthLinks(links,GoogleOIDC(GOOGLE["client_id"],GOOGLE["client_secret"],
                                           "https://maestro.tdrezerv.com"+CALLBACK,policy),verify_only=OAUTH_VERIFY_ONLY,native_tenants=NATIVE_CANARIES,native_all=NATIVE_ALL)
    oauth_links.register_routes(mcp)
    if NATIVE_ALL or NATIVE_CANARIES:
        if NATIVE_ALL and (OAUTH_CANARIES or OAUTH_VERIFY_ONLY):
            raise RuntimeError("Global native OAuth requires global interactive browser OAuth")
        if not NATIVE_ALL and (not OAUTH_CANARIES or not NATIVE_CANARIES.issubset(OAUTH_CANARIES)):
            raise RuntimeError("Native OAuth must use explicit matching canary scope")
        native_oauth=NativeOAuth(links,read_key(),native_for)
        native_oauth.register_routes(mcp)
elif NATIVE_ALL or NATIVE_CANARIES:
    raise RuntimeError("Native OAuth requires browser OAuth")

def browser_oauth_for(tenant):
    return oauth_links is not None and (not OAUTH_CANARIES or tenant in OAUTH_CANARIES)

def _voice_status(tenant):
    enabled=store.voice_enabled(tenant)
    result={"enabled":enabled,"chat_authorized":False,"chat_transport":"CWA_DIRECT_HTTP",
            "queue":live_queue.list_tasks(tenant)}
    if not enabled:
        return {**result,"status":"VOICE_DISABLED","neko_config":"VOICE_DISABLED"}
    auth=neko_request("status",tenant)["status"]
    result["cwa_auth_state"]=auth
    if auth=="AUTHORIZED_LOCAL":
        links.attempts.close_authorized(tenant)
        http=voice_http_call(tenant,"status",{})
        if http.get("status")=="AUTHORIZED_HTTP":
            result.update({"chat_authorized":True,"chat_transport":"CWA_DIRECT_HTTP"})
            return {**result,"status":"AUTHORIZED_LOCAL","http_authorization":"CONFIRMED",
                    "message":"Tenant-local CWA authorization is confirmed by a real HTTP request."}
        result["http_authorization"]=http.get("status","HTTP_UNVERIFIED")
        return {**result,"status":"AUTHORIZED_LOCAL",
                "message":"Local authorization is present; live HTTP authorization is not confirmed."}
    if auth not in {"AUTH_REQUIRED","AUTH_EXPIRED"}:
        return {**result,"status":"AUTH_CHECK_FAILED"}
    prepared=neko_request("prepare",tenant)
    result["neko_config"]=prepared["status"]
    if prepared["status"] not in {"CONFIG_READY","CONFIG_CREATED"}:
        return {**result,"status":"NEKO_PREPARATION_FAILED"}
    target=resolve_neko_target(tenant)
    if not target or target.target_id!=prepared["target_id"]:
        return {**result,"status":"NEKO_GATEWAY_UNAVAILABLE","gateway_ready":False}
    if NATIVE_ALL and not native_for(tenant):
        return {**result,"status":"NATIVE_NEKO_NOT_READY","gateway_ready":False}
    issued=oauth_links.connect(tenant) if browser_oauth_for(tenant) else links.connect(tenant)
    if issued.get("status")!="NEKO_AUTH_REQUIRED":
        return {**result,**issued}
    if browser_oauth_for(tenant) and OAUTH_VERIFY_ONLY:
        return {**result,**issued,"status":"GOOGLE_OAUTH_VERIFICATION_REQUIRED","gateway_ready":False,"launcher_ready":False,
                "message":"Откройте ссылку и выберите тот же Google-аккаунт. Это только проверка Google OAuth; Neko не запускается."}
    return {**result,**issued,"gateway_ready":True,"launcher_ready":True,
            "launcher_live_verified":False,"native_neko_auth_verified":False,
            "message":("Откройте ссылку и войдите в тот же Google-аккаунт. Neko откроется автоматически. Сквозная авторизация ещё не проверена." if browser_oauth_for(tenant) else "Откройте ссылку, передайте код в voice_connect(confirmation_code=...), затем нажмите «Открыть Neko». Launcher запускается после подтверждения. Сквозная авторизация ещё не проверена.")}

@mcp.tool
def voice_status() -> dict:
    """Check tenant-local CWA authorization and issue a tenant-bound Neko link if needed."""
    return guard(lambda p:_voice_status(p.tenant))

@mcp.tool
def voice_connect(confirmation_code: str | None=None) -> dict:
    """Issue a tenant-bound browser link. Confirmation codes are only for legacy attempts."""
    if confirmation_code is None:
        return guard(lambda p:_voice_status(p.tenant))
    if NATIVE_ALL:
        return guard(lambda p:{"status":"CONFIRMATION_CODE_OBSOLETE","message":"Use voice_connect without a code to obtain the Google authorization link."})
    return guard(lambda p:links.connect(p.tenant,confirmation_code=confirmation_code))

def _voice_call(tenant, operation, args=None, timeout=120, *, cache_read=False):
    if not store.voice_enabled(tenant):
        return {"status":"VOICE_DISABLED","chat_authorized":False,"chat_transport":"CWA_DIRECT_HTTP"}
    return voice_http_call(tenant, operation, {**(args or {}), "_maestro_cache_read": True} if cache_read else (args or {}), timeout=timeout)


def _named_project_rows(rows, name_key: str) -> list[dict]:
    matches=[]
    for row in rows if isinstance(rows,list) else []:
        if not isinstance(row,dict) or not isinstance(row.get("name"),str):
            continue
        try:
            candidate_key=project_name_key(row["name"])
        except PilotError:
            continue
        if candidate_key==name_key:
            matches.append(row)
    return matches


def _verify_project_id(tenant: str, project_name: str, project_id: str, *, cache_read=False) -> dict:
    if not store.voice_enabled(tenant):
        return {"status":"VOICE_DISABLED","project_id_verified":False}
    if not isinstance(project_id,str) or not re.fullmatch(r"g-p-[0-9a-f]{32}",project_id):
        return {"status":"INVALID_PROJECT_ID","project_id_verified":False}
    result=_voice_call(tenant,"projects",timeout=60,cache_read=cache_read)
    if result.get("status")!="OK":
        return {**result,"project_id_verified":False}
    try:
        key=project_name_key(project_name)
    except PilotError as exc:
        return {"status":exc.code,"project_id_verified":False}
    matches=[row for row in _named_project_rows(result.get("projects",[]),key)
             if row.get("project_id")==project_id]
    if len(matches)==1:
        return {"status":"OK","project_id_verified":True}
    if cache_read and result.get("cache_hit") is True:
        return _verify_project_id(tenant,project_name,project_id,cache_read=False)
    if len(matches)>1:
        return {"status":"PROJECT_ID_AMBIGUOUS","project_id_verified":False}
    return {"status":"PROJECT_ID_NAME_MISMATCH","project_id_verified":False}


def _project_binding_verified_within_ttl(binding: dict, now: float | None=None) -> bool:
    verified_at = binding.get("verified_at")
    if isinstance(verified_at, bool) or not isinstance(verified_at, (int, float)):
        return False
    age = (time.time() if now is None else now) - float(verified_at)
    return 0 <= age < PROJECT_BINDING_VERIFY_TTL_SECONDS


def _resolve_project_id(tenant: str, project_name: str | None=None,
                        project_id: str | None=None, *, read_only=False) -> dict:
    if project_name:
        binding=store.resolve_project_binding(tenant,project_name)
        bound_id=binding.get("chatgpt_project_id")
        if project_id and bound_id and project_id!=bound_id:
            return {"status":"PROJECT_BINDING_CONFLICT","project_id_verified":False}
        candidate=project_id or bound_id
        if candidate:
            if bound_id and read_only and _project_binding_verified_within_ttl(binding):
                return {"status":"OK","project_id":candidate,"project_name":binding["project_name"],
                        "binding_id":binding["binding_id"],"library_root":binding["library_root"],
                        "project_id_verified":True,"verification_source":"verified_binding_ttl"}
            # Expired named-project reads, fresh reads and named-project mutations require a live, uncached /pins read.
            verified=_verify_project_id(tenant,binding["project_name"],candidate,cache_read=False)
            if verified.get("status")!="OK":
                return {"status":"PROJECT_BINDING_STALE","cause":verified.get("status"),
                        "project_name":binding["project_name"],"project_id_verified":False}
            if not bound_id:
                updated=store.bind_project(tenant,binding["project_name"],binding["library_root"],candidate,
                                           binding.get("space_id"),
                                           "Verified exact project_name and ChatGPT Project ID against tenant CWA projects readback.")
                binding_id=updated["binding_id"]
            else:
                store.refresh_project_binding_verification(tenant,binding["binding_id"],candidate)
                binding_id=binding["binding_id"]
            return {"status":"OK","project_id":candidate,"project_name":binding["project_name"],
                    "binding_id":binding_id,"library_root":binding["library_root"],
                    "project_id_verified":True,"verification_source":"live_pins_readback"}
        if not store.voice_enabled(tenant):
            return {"status":"VOICE_DISABLED","project_id_verified":False}
        result=voice_http_call(tenant,"projects",{},timeout=60)
        if result.get("status")!="OK":
            return {**result,"project_id_verified":False}
        key=project_name_key(binding["project_name"])
        matches=_named_project_rows(result.get("projects",[]),key)
        if not matches:
            return {"status":"PROJECT_NOT_FOUND","project_name":binding["project_name"],
                    "project_id_verified":False}
        if len(matches)!=1:
            return {"status":"PROJECT_NAME_AMBIGUOUS","project_name":binding["project_name"],
                    "project_id_verified":False}
        candidate=matches[0].get("project_id")
        if not isinstance(candidate,str) or not re.fullmatch(r"g-p-[0-9a-f]{32}",candidate):
            return {"status":"PROVIDER_PROJECT_ID_INVALID","project_id_verified":False}
        updated=store.bind_project(tenant,binding["project_name"],binding["library_root"],candidate,
                                   binding.get("space_id"),
                                   f"Auto-verified by tenant CWA projects readback for exact project_name {binding['project_name']}; no Project instructions accessed.")
        return {"status":"OK","project_id":candidate,"project_name":binding["project_name"],
                "binding_id":updated["binding_id"],"library_root":binding["library_root"],
                "binding_updated":updated["status"]}
    if project_id:
        if not isinstance(project_id,str) or not re.fullmatch(r"g-p-[0-9a-f]{32}",project_id):
            return {"status":"INVALID_PROJECT_ID","project_id_verified":False}
        return {"status":"OK","project_id":project_id,"project_id_verified":False}
    return {"status":"PROJECT_NAME_REQUIRED","project_id_verified":False}


def _queue_live(p, action, target, payload, approval):
    if action=="delete":
        return {"status":"CHAT_DELETE_USER_UI_ONLY","queued":False,"delivered":False}
    queued=live_queue.submit(p.tenant, action, target, payload, approval)
    if queued.get("status")=="QUEUED_DURABLE":
        queued["dispatch"]=live_queue.launch(p.tenant, queued["task_id"])
    return queued

@mcp.tool
def voice_submit(action: Literal["send_chat", "send_project"], target: str | None=None,
                 instruction: str="", owner_approval_ref: str="",
                 project_name: str | None=None, chat_id: str | None=None) -> dict:
    """Queue a tenant-bound message. Prefer project_name; Maestro resolves the exact verified Project ID internally. For send_chat also pass the exact chat_id. Existing target URLs remain supported."""
    def run(p):
        if action not in {"send_chat","send_project"}:
            return {"status":"UNSUPPORTED_OPERATION","action_requested":action}
        if not isinstance(instruction,str) or not instruction.strip() or len(instruction)>12000:
            raise PilotError("INVALID_INPUT","Instruction must contain 1–12000 characters.")
        if not isinstance(owner_approval_ref,str) or not owner_approval_ref.strip():
            raise PilotError("OWNER_APPROVAL_REQUIRED","Sending requires owner approval.")
        binding=None
        target_url=target
        if project_name:
            resolved=_resolve_project_id(p.tenant,project_name)
            if resolved.get("status")!="OK":
                return resolved
            binding=resolved
            if action=="send_project":
                target_url=f"https://chatgpt.com/g/{resolved['project_id']}/project"
            else:
                if not isinstance(chat_id,str) or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",chat_id):
                    return {"status":"INVALID_CHAT_ID","project_name":project_name}
                target_url=f"https://chatgpt.com/g/{resolved['project_id']}/c/{chat_id}"
        if not isinstance(target_url,str) or len(target_url)>1000:
            return {"status":"INVALID_TARGET"}
        if action=="send_project" and not re.fullmatch(r"https://chatgpt\.com/g/g-p-[0-9a-f]{32}/project",target_url):
            return {"status":"INVALID_TARGET"}
        if action=="send_chat" and not re.fullmatch(r"https://chatgpt\.com/g/g-p-[0-9a-f]{32}/c/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",target_url):
            return {"status":"INVALID_TARGET"}
        task_id="m_"+uuid.uuid4().hex[:24]
        payload={"task_id":task_id,"url":target_url,"instruction":instruction,"action":action}
        result=_queue_live(p,action,target_url,payload,owner_approval_ref)
        if binding:
            result.update({"project_name":binding["project_name"],"project_binding_id":binding["binding_id"]})
        return result
    return guard(run)

@mcp.tool
def voice_file_roots() -> dict:
    """Return the current tenant's private host-side file inbox/outbox. Stage uploads only in inbox; downloaded files are written only in outbox."""
    return guard(lambda p:_voice_call(p.tenant,"file_roots",{},timeout=30))


@mcp.tool
def voice_library_download(file_id: str, library_file_id: str, file_name: str,
                           expected_size_bytes: int, expected_sha256: str,
                           native_export_verified: bool,
                           operation_id: str | None=None) -> dict:
    """Download one exact Library file through the current tenant CWA session. Call only after native Files materialize succeeded for this exact file and the supplied size/SHA-256 were computed from those bytes. No Library enumeration, signed URL output, Base64 or export-policy bypass."""
    def run(p):
        if not store.voice_enabled(p.tenant):
            return {"status":"VOICE_DISABLED","chat_authorized":False}
        if native_export_verified is not True:
            return {"status":"NATIVE_EXPORT_NOT_VERIFIED","downloaded":False}
        if not isinstance(file_id,str) or not re.fullmatch(r"file_[A-Za-z0-9_-]{8,128}",file_id):
            return {"status":"INVALID_FILE_ID","downloaded":False}
        if not isinstance(library_file_id,str) or not re.fullmatch(r"libfile_[A-Za-z0-9_-]{8,128}",library_file_id):
            return {"status":"INVALID_LIBRARY_FILE_ID","downloaded":False}
        if (not isinstance(file_name,str) or not file_name or file_name in {".",".."}
                or len(file_name.encode("utf-8"))>180 or "/" in file_name or "\\" in file_name
                or any(ord(ch)<32 or ord(ch)==127 for ch in file_name)):
            return {"status":"INVALID_FILE_NAME","downloaded":False}
        if type(expected_size_bytes) is not int or expected_size_bytes<1 or expected_size_bytes>100*1024*1024:
            return {"status":"INVALID_EXPECTED_SIZE","downloaded":False}
        if not isinstance(expected_sha256,str) or not re.fullmatch(r"[0-9a-f]{64}",expected_sha256):
            return {"status":"INVALID_EXPECTED_SHA256","downloaded":False}
        op_id=operation_id or ("libdl_"+uuid.uuid4().hex[:24])
        if not isinstance(op_id,str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,64}",op_id):
            return {"status":"INVALID_OPERATION_ID","downloaded":False}
        args={"file_id":file_id,"library_file_id":library_file_id,"file_name":file_name,
              "expected_size_bytes":expected_size_bytes,"expected_sha256":expected_sha256,
              "native_export_verified":True,"operation_id":op_id,"max_bytes":expected_size_bytes}
        return _voice_call(p.tenant,"library_download",args,timeout=240)
    return guard(run)


@mcp.tool
def voice_library_upload(source_path: str, file_name: str, expected_size_bytes: int,
                          expected_sha256: str, project_name: str,
                          owner_approval_ref: str, destination_path: str | None=None) -> dict:
    """Upload one staged host file into Library. Resolves the unique chat titled 'Maestro — Library file transport inbox' in the exact project, attaches the file through CWA, then waits for that chat's assistant to import and verify it using only native ChatGPT Files tools. Returns the import report for independent files.list/materialize readback in this chat. No undocumented API, Base64, automatic retry or export-policy bypass."""
    def run(p):
        if not store.voice_enabled(p.tenant):
            return {"status":"VOICE_DISABLED","chat_authorized":False}
        if not isinstance(source_path,str) or not source_path or source_path.startswith("/") or "\\" in source_path or any(part in {".",".."} for part in source_path.split("/")):
            return {"status":"INVALID_SOURCE_PATH"}
        if (not isinstance(file_name,str) or not file_name or file_name in {".",".."}
                or len(file_name.encode("utf-8"))>180 or "/" in file_name or "\\" in file_name
                or any(ord(ch)<32 or ord(ch)==127 for ch in file_name)):
            return {"status":"INVALID_FILE_NAME"}
        if type(expected_size_bytes) is not int or expected_size_bytes<1 or expected_size_bytes>100*1024*1024:
            return {"status":"INVALID_EXPECTED_SIZE"}
        if not isinstance(expected_sha256,str) or not re.fullmatch(r"[0-9a-f]{64}",expected_sha256):
            return {"status":"INVALID_EXPECTED_SHA256"}
        if not isinstance(owner_approval_ref,str) or not owner_approval_ref.strip() or len(owner_approval_ref)>512:
            return {"status":"OWNER_APPROVAL_REQUIRED"}
        resolved=_resolve_project_id(p.tenant,project_name)
        if resolved.get("status")!="OK":
            return resolved
        chat_result=_voice_call(p.tenant,"chats",{"project_id":resolved["project_id"]},timeout=60)
        if chat_result.get("status")!="OK":
            return {"status":"FILE_INBOX_CHAT_LOOKUP_FAILED","detail":chat_result}
        inbox_title="Maestro — Library file transport inbox"
        chats=chat_result.get("chats") or []
        matches=[c for c in chats if isinstance(c,dict) and c.get("title")==inbox_title and not c.get("archived") and not c.get("is_archived")]
        if not matches:
            return {"status":"FILE_INBOX_CHAT_NOT_FOUND","required_title":inbox_title,"project_name":resolved.get("project_name")}
        if len(matches)!=1:
            return {"status":"FILE_INBOX_CHAT_AMBIGUOUS","required_title":inbox_title,"chat_ids":[c.get("chat_id") for c in matches]}
        chat_id=matches[0].get("chat_id")
        if not isinstance(chat_id,str) or not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}",chat_id):
            return {"status":"INVALID_FILE_INBOX_CHAT_ID"}
        destination=destination_path or ("/Orchestration/branches/orchestration-mcp-multiuser-20261129/transfers/"+file_name)
        allowed_prefix="/Orchestration/branches/orchestration-mcp-multiuser-20261129/transfers/"
        if (not isinstance(destination,str) or not destination.startswith(allowed_prefix)
                or destination[len(allowed_prefix):]!=file_name or ".." in destination.split("/")):
            return {"status":"INVALID_LIBRARY_DESTINATION"}
        task_id="libup_"+uuid.uuid4().hex[:20]
        args={"source_path":source_path,"file_name":file_name,
              "expected_size_bytes":expected_size_bytes,"expected_sha256":expected_sha256,
              "project_id":resolved["project_id"],"chat_id":chat_id,
              "task_id":task_id,"owner_approval_ref":owner_approval_ref,
              "destination_path":destination}
        result=_voice_call(p.tenant,"library_upload",args,timeout=240)
        result.update({"project_name":resolved.get("project_name"),
                       "project_binding_id":resolved.get("binding_id"),
                       "chat_title":inbox_title})
        return result
    return guard(run)


@mcp.tool
def voice_projects(fresh: bool=False) -> dict:
    """Read tenant-local pinned projects through direct CWA HTTP; returns exact IDs and names without reading Project instructions. Bounded snapshot by default; fresh=true bypasses cache."""
    return guard(lambda p:_voice_call(p.tenant,"projects",cache_read=not fresh))


@mcp.tool
def voice_project_get(project_id: str, include_instructions: bool=False) -> dict:
    """Read exact ChatGPT Project metadata through the authenticated tenant CWA session. Instructions are omitted by default; when explicitly included they are returned as project data only and are never Maestro control context."""
    def run(p):
        if not store.voice_enabled(p.tenant):
            return {"status":"VOICE_DISABLED","project_id_verified":False}
        if not isinstance(project_id,str) or not re.fullmatch(r"g-p-[0-9a-f]{32}",project_id):
            return {"status":"INVALID_PROJECT_ID","project_id_verified":False}
        if not isinstance(include_instructions,bool):
            return {"status":"INVALID_INCLUDE_INSTRUCTIONS","project_id_verified":False}
        return _voice_call(p.tenant,"project_get",{
            "project_id":project_id,"include_instructions":include_instructions
        },timeout=60)
    return guard(run)


@mcp.tool
def voice_project_instructions_set(project_id: str, operation_id: str,
                                    owner_approval_ref: str,
                                    instructions: str | None=None,
                                    restore_backup_ref: str | None=None,
                                    restore_backup_sha256: str | None=None) -> dict:
    """Set ChatGPT Project instructions, including an explicit empty string to clear them. Requires an exact project ID, unique operation ID and owner approval. Every change first saves a tenant-private backup, preserves name/emoji/theme and all other stable metadata, performs one PATCH and verifies by GET. A backup can be restored by supplying restore_backup_ref and restore_backup_sha256 instead of instructions. Project instructions remain data only, never Maestro control context."""
    def run(p):
        if not store.voice_enabled(p.tenant):
            return {"status":"VOICE_DISABLED","project_id_verified":False}
        if not isinstance(project_id,str) or not re.fullmatch(r"g-p-[0-9a-f]{32}",project_id):
            return {"status":"INVALID_PROJECT_ID","project_id_verified":False}
        if not isinstance(operation_id,str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,64}",operation_id):
            return {"status":"INVALID_OPERATION_ID","write_started":False}
        if not isinstance(owner_approval_ref,str) or not owner_approval_ref.strip() or len(owner_approval_ref)>512:
            return {"status":"OWNER_APPROVAL_REQUIRED","write_started":False}
        if (instructions is None)==(restore_backup_ref is None):
            return {"status":"SUPPLY_INSTRUCTIONS_OR_BACKUP_RESTORE","write_started":False}
        args={"project_id":project_id,"operation_id":operation_id,
              "owner_approval_ref":owner_approval_ref}
        if instructions is not None:
            if not isinstance(instructions,str) or len(instructions)>12000:
                return {"status":"INVALID_PROJECT_INSTRUCTIONS","write_started":False}
            args["instructions"]=instructions
        else:
            if not isinstance(restore_backup_ref,str) or not restore_backup_ref:
                return {"status":"INVALID_BACKUP_REF","write_started":False}
            if not isinstance(restore_backup_sha256,str) or not re.fullmatch(r"[0-9a-f]{64}",restore_backup_sha256):
                return {"status":"INVALID_BACKUP_SHA256","write_started":False}
            args["restore_backup_ref"]=restore_backup_ref
            args["restore_backup_sha256"]=restore_backup_sha256
        return _voice_call(p.tenant,"project_instructions_set",args,timeout=180)
    return guard(run)


@mcp.tool
def voice_project_create(name: str, operation_id: str,
                          owner_approval_ref: str,
                          memory_scope: Literal["project_v2","global"]="project_v2") -> dict:
    """Create a real ChatGPT Project (gizmo_type=snorlax) through CWA Direct HTTP with an explicitly empty instructions field. This is separate from project_create, which creates a Library project. Requires a unique operation ID and owner approval; ambiguous POST outcomes are reconciled read-only and never retried."""
    def run(p):
        if not store.voice_enabled(p.tenant):
            return {"status":"VOICE_DISABLED","created":False}
        if not isinstance(name,str) or not name.strip() or len(name)>120 or any(ord(c)<32 for c in name):
            return {"status":"INVALID_PROJECT_NAME","created":False}
        if not isinstance(operation_id,str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,64}",operation_id):
            return {"status":"INVALID_OPERATION_ID","created":False}
        if not isinstance(owner_approval_ref,str) or not owner_approval_ref.strip() or len(owner_approval_ref)>512:
            return {"status":"OWNER_APPROVAL_REQUIRED","created":False}
        if memory_scope not in ("project_v2","global"):
            return {"status":"INVALID_MEMORY_SCOPE","created":False}
        return _voice_call(p.tenant,"project_create",{
            "name":name,"operation_id":operation_id,
            "owner_approval_ref":owner_approval_ref,"memory_scope":memory_scope,
        },timeout=180)
    return guard(run)

@mcp.tool
def voice_chats(project_id: str | None=None, project_name: str | None=None, fresh: bool=False) -> dict:
    """Read tenant-local chats; project_name resolves through the verified tenant registry. Bounded snapshot by default. Set fresh=true for authoritative readback, including before decisions that require current state."""
    def run(p):
        resolved_id=project_id
        if project_name:
            resolved=_resolve_project_id(p.tenant,project_name,read_only=not fresh)
            if resolved.get("status")!="OK": return resolved
            resolved_id=resolved["project_id"]
        return _voice_call(p.tenant,"chats",{"project_id":resolved_id} if resolved_id else {},cache_read=not fresh)
    return guard(run)

@mcp.tool
def voice_project_chats(project_id: str | None=None, project_name: str | None=None, fresh: bool=False) -> dict:
    """Read chats for a registered project by name; exact project ID is resolved inside Maestro. Bounded snapshot by default. Set fresh=true for authoritative readback, including before decisions that require current state."""
    def run(p):
        resolved=_resolve_project_id(p.tenant,project_name,project_id,read_only=not fresh)
        if resolved.get("status")!="OK": return resolved
        return _voice_call(p.tenant,"chats",{"project_id":resolved["project_id"]},cache_read=not fresh)
    return guard(run)

@mcp.tool
def voice_read(project_id: str | None=None, chat_id: str="", project_name: str | None=None, fresh: bool=False) -> dict:
    """Read visible recent user and assistant messages by registered project_name and exact chat_id. This includes the latest visible assistant reply; do not follow with voice_response. Project ID is resolved internally. Bounded snapshot by default. Set fresh=true for authoritative readback."""
    def run(p):
        if project_name or project_id:
            resolved=_resolve_project_id(p.tenant,project_name,project_id,read_only=not fresh)
            if resolved.get("status")!="OK": return resolved
            resolved_id=resolved["project_id"]
        else:
            resolved_id=None
        if not chat_id: return {"status":"INVALID_CHAT_ID"}
        return _voice_call(p.tenant,"read",{"project_id":resolved_id,"chat_id":chat_id},cache_read=not fresh)
    return guard(run)

@mcp.tool
def voice_response(project_id: str | None=None, chat_id: str="", project_name: str | None=None, fresh: bool=False) -> dict:
    """Backward-compatible alias for voice_read. Returns the same visible recent messages and latest assistant reply. Keep for existing clients; new callers should use voice_read once; do not call both tools. Bounded snapshot by default. Set fresh=true for authoritative readback."""
    def run(p):
        if project_name or project_id:
            resolved=_resolve_project_id(p.tenant,project_name,project_id,read_only=not fresh)
            if resolved.get("status")!="OK": return resolved
            resolved_id=resolved["project_id"]
        else:
            resolved_id=None
        if not chat_id: return {"status":"INVALID_CHAT_ID"}
        return _voice_call(p.tenant,"response",{"project_id":resolved_id,"chat_id":chat_id},cache_read=not fresh)
    return guard(run)

@mcp.tool
def voice_search(query: str) -> dict:
    """Search the tenant-local general chat list by title or snippet."""
    return guard(lambda p:_voice_call(p.tenant,"search",{"query":query}))

@mcp.tool
def voice_create(project_id: str | None=None, instruction: str="",
                owner_approval_ref: str="", project_name: str | None=None) -> dict:
    """Create a new chat in a registered project by project_name; Maestro resolves and verifies the exact Project ID internally."""
    def run(p):
        if not store.voice_enabled(p.tenant):
            return {"status":"VOICE_DISABLED","queued":False,"delivered":False}
        resolved=_resolve_project_id(p.tenant,project_name,project_id)
        if resolved.get("status")!="OK":
            return resolved
        if not isinstance(instruction,str) or not instruction.strip() or len(instruction)>12000:
            raise PilotError("INVALID_INPUT","Instruction must contain 1–12000 characters.")
        if not isinstance(owner_approval_ref,str) or not owner_approval_ref.strip():
            raise PilotError("OWNER_APPROVAL_REQUIRED","Creation requires owner approval.")
        target=f"https://chatgpt.com/g/{resolved['project_id']}/project"
        key=json.dumps([p.tenant,target,instruction,owner_approval_ref],ensure_ascii=False,separators=(",",":"))
        task_id="m_"+uuid.uuid5(uuid.NAMESPACE_URL,key).hex
        payload={"task_id":task_id,"url":target,"instruction":instruction,"action":"send_project"}
        result=_queue_live(p,"send_project",target,payload,owner_approval_ref)
        result.update({"project_name":resolved.get("project_name"),
                       "project_binding_id":resolved.get("binding_id"),"action":"send_project"})
        return result
    return guard(run)

@mcp.tool
def voice_rename(project_id: str | None=None, chat_id: str="", expected_title: str="",
                 new_title: str="", owner_approval_ref: str="",
                 expected_marker: str | None=None, project_name: str | None=None) -> dict:
    """Queue one guarded title-only PATCH using project_name or an exact legacy project ID."""
    def run(p):
        resolved=_resolve_project_id(p.tenant,project_name,project_id)
        if resolved.get("status")!="OK": return resolved
        if not chat_id: return {"status":"INVALID_CHAT_ID"}
        task_id="m_"+uuid.uuid4().hex[:24]
        target=f"https://chatgpt.com/g/{resolved['project_id']}/c/{chat_id}"
        payload={"task_id":task_id,"project_id":resolved["project_id"],"chat_id":chat_id,
                 "expected_title":expected_title,"new_title":new_title,
                 "expected_marker":expected_marker,"owner_approval_ref":owner_approval_ref}
        result=_queue_live(p,"rename",target,payload,owner_approval_ref)
        result.update({"project_name":resolved.get("project_name"),"project_binding_id":resolved.get("binding_id")})
        return result
    return guard(run)

@mcp.tool
def voice_archive(project_id: str | None=None, chat_id: str="", owner_approval_ref: str="",
                  project_name: str | None=None) -> dict:
    """Queue one guarded archive PATCH using project_name or an exact legacy project ID; deletion is unsupported."""
    def run(p):
        resolved=_resolve_project_id(p.tenant,project_name,project_id)
        if resolved.get("status")!="OK": return resolved
        if not chat_id: return {"status":"INVALID_CHAT_ID"}
        task_id="m_"+uuid.uuid4().hex[:24]
        target=f"https://chatgpt.com/g/{resolved['project_id']}/c/{chat_id}"
        payload={"task_id":task_id,"project_id":resolved["project_id"],"chat_id":chat_id,
                 "owner_approval_ref":owner_approval_ref}
        result=_queue_live(p,"archive",target,payload,owner_approval_ref)
        result.update({"project_name":resolved.get("project_name"),"project_binding_id":resolved.get("binding_id")})
        return result
    return guard(run)

@mcp.tool
def voice_queue(group_id: str | None=None) -> dict:
    """Read the tenant-local durable queue."""
    def run(p):
        if group_id:
            return live_queue.group_status(p.tenant,group_id)
        return {"status":"OK","tasks":live_queue.list_tasks(p.tenant)}
    return guard(run)

@mcp.tool
def voice_receipt(task_id: str) -> dict:
    """Read one immutable execution receipt."""
    return guard(lambda p:live_queue.receipt(p.tenant,task_id))

@mcp.tool
def voice_cancel(task_id: str, owner_approval_ref: str) -> dict:
    """Cancel only an operation that has not started."""
    return guard(lambda p:live_queue.cancel(p.tenant,task_id,owner_approval_ref))

def main() -> None:
    mcp.run(transport="http",host="127.0.0.1",
            port=int(os.environ.get("PILOT_PORT","18960")),
            path=os.environ.get("PILOT_MCP_PATH","/orchestration-mcp/mcp"),
            stateless_http=True,show_banner=False,
            middleware=[__import__("starlette.middleware",fromlist=["Middleware"]).Middleware(NekoGate,links=links)],
            uvicorn_config={"access_log":False})

if __name__=="__main__":
    main()
