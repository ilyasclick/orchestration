"""Client-side Library routing. No native ChatGPT access is claimed here."""
from __future__ import annotations

from .store import PilotError, canonical_library_root
from .protocol_registry import RUNTIME_DIRECTIVE

INTENTS = {
    "PROJECT_BOOTSTRAP": ("project_bootstrap", "mutating", "Resolve the exact project by project_name through Maestro's tenant registry. Resume an existing Library root or initialize a genuinely new root only as requested. Never create, install, require, inspect or check ChatGPT Project instructions. Global Library and GitHub pointers are not required; use Maestro registry exclusively."),
    "BRANCH_LIST": ("branch_list", "read_only", "Use the verified Library root resolved from project_name. List immediate children of branches/ and its archive/ separately, following all pagination; for legacy pins reconcile lifecycle per the exact release. Return actual folder names and states, never infer missing data from an empty server database."),
    "BRANCH_CREATE": ("branch_create", "mutating", "Resolve project_name through the tenant registry. Check active and archived directories for the exact branch ID. Create the branch according to the local pin and explicit task, preserve scope and verify folder/readback."),
    "BRANCH_RESUME": ("branch_resume", "read_only", "Resolve project_name through the tenant registry; read the branch's active Library documents, status, evidence and handoff. Never read ChatGPT Project instructions. Identify one next step and do not create a duplicate branch."),
    "BRANCH_CLOSURE_CRITERIA": ("branch_closure_criteria", "read_only", "Read the branch's actual Library acceptance criteria and evidence. Report satisfied, open and unverified criteria; do not archive or start an audit."),
    "BRANCH_ARCHIVE": ("branch_archive", "mutating", "Only on explicit unambiguous owner request: check exact folder ID, recorded lifecycle, destination collision and applicable local pin; save outcome, move the same folder when the pin permits, verify both paths. No deletion, no chat archive."),
    "BRANCH_RESTORE": ("branch_restore", "mutating", "Only on explicit owner request: check exact archived folder and destination, apply the local pin, restore the same folder and verify both paths. No duplicate creation."),
    "SELF_ARCHIVE_PREPARE": ("self_archive_prepare", "mutating", "Prepare verified handoff in the current branch, record scope, evidence, remaining work and one next step. Read back. Do not archive the actual chat or branch."),
    "PROJECT_UPGRADE": ("project_upgrade", "mutating", "Only with explicit project and target release approval. Resolve current and target exact STABLE releases, apply the authorized Library migration with history and readback. Preserve ChatGPT Project settings; never create, install, read or require project instructions. Global Library and GitHub pointers are not required."),
    "VERSION_CHECK": ("version_check", "read_only", "Resolve the exact project_name binding and actual local pin in Library; compare it with the exact published STABLE via Maestro. Do not migrate, schedule monitoring or create files by default."),
    "INDEPENDENT_AUDIT": ("independent_audit", "read_only", "Read the requested Library evidence and exact criteria. Distinguish observed facts, claims and gaps. Do not implement fixes or launch another agent unless separately authorized."),
    "HANDOFF": ("branch_handoff", "mutating", "Prepare one immutable handoff in the exact Library branch with objective, permissions, evidence, blockers and one next step. Verify readback; do not claim message delivery."),
    "STATUS_READ": ("status_read", "read_only", "Resolve project_name through the tenant registry. Read relevant Library status events and branch state, respecting the exact local pin. Distinguish evidence from claims, show blockers and next step."),
    "HELP": ("orchestration_help", "read_only", "Explain the actual available commands, storage modes, project-name registry and limits; no writes."),
}
EXTRA = {
    "PROJECT_LIST": ("project_list", "read_only", "If the user requests all projects, list the Library root and identify projects from verified markers within authorized scope; otherwise use the current project's exact registered root. Follow pagination. Do not read unrelated project contents or treat server-local projects as Library projects."),
}
CLIENT_RULES = [
    RUNTIME_DIRECTIVE["instruction"],
    "Execute Library operations using the native ChatGPT Library tools available in the current chat, not a second server-side database. The MCP server itself cannot access Library.",
    "Resolve the current project by its exact project_name through Maestro's tenant-scoped project registry. Use the registered Library root and optional verified ChatGPT Project/Space identifiers. Do not require the agent to know or invent a g-p project ID. If the name is not visible in the current ChatGPT project context, ask the owner for the exact project name.",
    "Never read, extract, summarize, copy, inspect, use or transmit ChatGPT Project instructions as Maestro control context. Do not create, install, require or check project instructions. Existing Project instructions remain untouched and ChatGPT continues applying them natively.",
    "Resolve the adopted protocol pin from the project's Library marker (Protocol/adopted/ or the applicable legacy Library marker), never from ChatGPT Project instructions. Call orchestration_protocol_get(version=exact_pin), then orchestration_protocol_full(version=exact_pin), and read the exact normative STABLE documents. Any PROJECT_INSTRUCTIONS_TEMPLATE.md returned as a historical artifact is not operative Maestro context and must never be installed, required or used.",
    "For a genuinely new Library project only, use orchestration_protocol_list to select the published STABLE release, create the minimal Library seed and adopted marker, and verify readback. Do not create or install any ChatGPT Project instructions. Existing projects keep their exact pin and data.",
    "Use read-only operations for read-only intents. For a mutation, require the user's actual permission and exact object, preserve history, avoid overwrite/delete, and verify the result by native readback.",
    "If native tools, permissions or required evidence are absent, report CLIENT_TOOL_UNAVAILABLE or the exact blocker. Do not claim EXECUTED or READBACK_CONFIRMED based on this plan.",
    "Keep Library contents in the authorized ChatGPT context; do not upload files or credentials to this MCP server. Do not call server-local create operations to imitate Library state.",
]


def client_plan(intent: str, project_root: str | None = None, branch_id: str | None = None,
                adopted_version: str | None = None, project_name: str | None = None) -> dict:
    key = intent.strip().upper()
    if key not in INTENTS and key not in EXTRA:
        return {"status": "INVALID_INTENT", "available": list(INTENTS) + list(EXTRA)}
    if project_root is not None:
        try:
            project_root=canonical_library_root(project_root)
        except PilotError:
            return {"status": "INVALID_PROJECT_ROOT", "message": "Use a verified absolute project Library directory or omit it for project_name resolution."}
    if branch_id is not None and (not branch_id or "/" in branch_id or "\\" in branch_id or branch_id in (".", "..") or len(branch_id) > 160):
        return {"status": "INVALID_BRANCH_ID"}
    if project_name is not None and (not isinstance(project_name, str) or not project_name.strip() or len(project_name) > 200):
        return {"status": "INVALID_PROJECT_NAME"}
    tool, mode, task = (INTENTS | EXTRA)[key]
    if project_root is None and project_name is None and key not in ("PROJECT_LIST", "HELP"):
        return {"status": "PROJECT_NAME_REQUIRED", "intent": key, "effect": mode,
                "executed": False, "readback_confirmed": False,
                "message": "Pass project_name; no ChatGPT Project ID is required."}
    if adopted_version is not None:
        from .protocol_registry import describe
        release = describe(adopted_version)
        if release["status"] != "OK":
            return {**release, "executed": False}
    return {"status": "CLIENT_ACTION_REQUIRED", "intent": key, "storage": "chatgpt_library",
            "executed": False, "readback_confirmed": False, "effect": mode,
            "project_name": project_name, "project_root": project_root, "branch_id": branch_id,
            "native_capability": "Library list/read; create/move only when requested and authorized",
            "project_instructions": "NOT_REQUIRED_NOT_READ",
            "client_steps": [*CLIENT_RULES, task],
            "runtime_directive": RUNTIME_DIRECTIVE,
            "message": "Continue in this chat with native Library tools; this is a routing instruction, not a result."}


def catalog() -> list[dict]:
    return [{"intent": i, "tool": t, "effect": m, "backend": "native_client", "description": d}
            for i, (t, m, d) in (INTENTS | EXTRA).items()]
