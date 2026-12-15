"""Client-side Library routing. No native ChatGPT access is claimed here."""
from __future__ import annotations

INTENTS = {
    "PROJECT_BOOTSTRAP": ("project_bootstrap", "mutating", "Discover the exact project root and adopted version. Resume an existing project or initialize a genuinely new one only as requested. Use the applicable release's bootstrap rules and verify created directories and files."),
    "BRANCH_LIST": ("branch_list", "read_only", "Use the current project's verified root. List immediate children of branches/ and its archive/ separately, following all pagination; for legacy pins reconcile lifecycle per the exact release. Return actual folder names and states, never infer missing data from an empty server database."),
    "BRANCH_CREATE": ("branch_create", "mutating", "Check active and archived directories for the exact branch ID. Create the branch according to the local pin and explicit task, preserve scope and verify folder/readback."),
    "BRANCH_RESUME": ("branch_resume", "read_only", "Resolve exact existing branch, read its active instructions, status, evidence and handoff, identify one next step. Do not create a duplicate branch."),
    "BRANCH_CLOSURE_CRITERIA": ("branch_closure_criteria", "read_only", "Read the branch's actual acceptance criteria and evidence. Report satisfied, open and unverified criteria; do not archive or start an audit."),
    "BRANCH_ARCHIVE": ("branch_archive", "mutating", "Only on explicit unambiguous owner request: check exact folder ID, recorded lifecycle, destination collision and applicable local pin; save outcome, move the same folder when the pin permits, verify both paths. No deletion, no chat archive."),
    "BRANCH_RESTORE": ("branch_restore", "mutating", "Only on explicit owner request: check exact archived folder and destination, apply the local pin, restore the same folder and verify both paths. No duplicate creation."),
    "SELF_ARCHIVE_PREPARE": ("self_archive_prepare", "mutating", "Prepare verified handoff in the current branch, record scope, evidence, remaining work and one next step. Read back. Do not archive the actual chat or branch."),
    "PROJECT_UPGRADE": ("project_upgrade", "mutating", "Only with explicit project and target release approval. Resolve current and target exact STABLE releases, apply the authorized migration with history and readback; do not change unrelated projects or claim ChatGPT settings were updated. Produce required project instructions."),
    "PROJECT_CONVERT_TO_MAESTRO": ("project_convert_to_maestro", "mutating", "Resolve exact local pin; use the dedicated conversion tool. Change only project instructions/protocol source, preserve project state and verify in a fresh chat. No PROJECT_UPGRADE."),
    "VERSION_CHECK": ("version_check", "read_only", "Resolve the actual local pin and exact published STABLE; compare them. Do not migrate, schedule monitoring or create files by default."),
    "INDEPENDENT_AUDIT": ("independent_audit", "read_only", "Read the requested evidence and exact criteria. Distinguish observed facts, claims and gaps. Do not implement fixes or launch another agent unless separately authorized."),
    "HANDOFF": ("branch_handoff", "mutating", "Prepare one immutable handoff in the exact branch with objective, permissions, evidence, blockers and one next step. Verify readback; do not claim message delivery."),
    "STATUS_READ": ("status_read", "read_only", "Read the current project's relevant status events and branch state, respecting the local pin. Distinguish evidence from claims, show blockers and next step."),
    "HELP": ("orchestration_help", "read_only", "Explain the actual available commands, storage modes and limits; no writes."),
}
EXTRA = {
    "PROJECT_CONVERT_ROLLBACK": ("project_convert_rollback", "mutating", "Use the dedicated rollback tool and the exact prior conversion receipt; restore only settings, never pin or data."),
    "PROJECT_LIST": ("project_list", "read_only", "If the user requests all projects, list the Library root and identify projects from verified markers within authorized scope; otherwise use the current project's exact root. Follow pagination. Do not read unrelated project contents or treat server-local projects as Library projects."),
}
CLIENT_RULES = [
    "Execute the requested operation using the native ChatGPT Library tools available in the current chat, not a second server-side database. The MCP server itself cannot access Library.",
    "Resolve PROJECT_ROOT from current project instructions or an explicit verified path. Do not invent a root, expand scope or assume this product's bundled release is the project's adopted version.",
    "Resolve the confirmed local pin using native Library in the target project only. Call Maestro orchestration_protocol_get(version=exact_pin), then read every document in read_order with orchestration_protocol_file(version,file) or orchestration_protocol_full(version). Do not read the development Library to resolve a protocol; if exact STABLE or inheritance is unavailable, stop dangerous writes. For a genuinely new project or explicitly requested latest upgrade only, use orchestration_protocol_list. Read local rules, relevant events and branch documents; do not migrate automatically.",
    "Use read-only operations for read-only intents. For a mutation, require the user's actual permission and exact object, preserve history, avoid overwrite/delete, and verify the result by native readback.",
    "If native tools, permissions or required evidence are absent, report CLIENT_TOOL_UNAVAILABLE or the exact blocker. Do not claim EXECUTED or READBACK_CONFIRMED based on this plan.",
    "Keep Library contents in the authorized ChatGPT context; do not upload files or credentials to this MCP server. Do not call server-local create operations to imitate Library state.",
]
def client_plan(intent: str, project_root: str | None = None, branch_id: str | None = None, adopted_version: str | None = None) -> dict:
    key = intent.strip().upper()
    if key not in INTENTS and key not in EXTRA:
        return {"status":"INVALID_INTENT","available":list(INTENTS)}
    if project_root is not None and (not project_root.startswith("/") or ".." in project_root.split("/") or "\\" in project_root or len(project_root)>512):
        return {"status":"INVALID_PROJECT_ROOT","message":"Use a verified absolute Library directory or omit it for current project context."}
    if branch_id is not None and (not branch_id or "/" in branch_id or "\\" in branch_id or branch_id in (".","..") or len(branch_id)>160):
        return {"status":"INVALID_BRANCH_ID"}
    if key in ("PROJECT_CONVERT_TO_MAESTRO","PROJECT_CONVERT_ROLLBACK"):
        from .conversion import conversion_plan
        return conversion_plan(project_root,adopted_version,key=="PROJECT_CONVERT_ROLLBACK")
    if adopted_version is not None:
        from .protocol_registry import describe
        release=describe(adopted_version)
        if release["status"]!="OK":
            return {**release,"executed":False}
    tool, mode, task = (INTENTS | EXTRA)[key]
    return {"status":"CLIENT_ACTION_REQUIRED","intent":key,"storage":"chatgpt_library",
            "executed":False,"readback_confirmed":False,"effect":mode,
            "project_root":project_root,"branch_id":branch_id,"native_capability":"Library list/read; create/move only when requested and authorized",
            "client_steps":[*CLIENT_RULES,task],
            "message":"Continue in this chat with native Library tools; this is a routing instruction, not a result."}

def catalog() -> list[dict]:
    return [{"intent":i,"tool":t,"effect":m,"backend":"native_client","description":d} for i,(t,m,d) in (INTENTS | EXTRA).items()]

