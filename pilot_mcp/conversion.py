"""Client-mediated, non-migrating conversion and rollback."""
from pathlib import Path
from .protocol_registry import describe

TEMPLATE=Path(__file__).with_name("PROJECT_INSTRUCTIONS_MAESTRO.md")

def verified_root(root):
    return isinstance(root,str) and root.startswith("/") and root.strip("/") and all(
        p not in ("", ".", "..") for p in root.strip("/").split("/")) and not any(
        ord(c)<32 or c=="\\" for c in root) and len(root)<=512

def conversion_plan(project_root, adopted_version, rollback=False):
    if not verified_root(project_root):
        return {"status":"INVALID_PROJECT_ROOT","executed":False}
    root="/"+project_root.strip("/")+"/"
    if root.casefold()=="/orchestration/":
        return {"status":"DEVELOPMENT_PROJECT_EXCLUDED","executed":False}
    if not adopted_version:
        return {"status":"LOCAL_PROTOCOL_UNRESOLVED","executed":False,"block_mutations":True}
    release=describe(adopted_version)
    if release["status"]!="OK" and not rollback:
        return {**release,"executed":False}
    template=TEMPLATE.read_text(encoding="utf-8").replace("PROJECT_ROOT",root)
    steps=[
        "Confirm explicit owner approval for this exact project and action; resolve exact local pin from native Library, not this caller-supplied value alone.",
        "Read verified STABLE and inheritance from Maestro; check project-local rules and references for dependencies on the development Library. Record actual pin, branch/history/data inventory and permissions read-only; if unresolved or incompatible stop.",
        "Capture the actual previous ChatGPT Project instructions locally in a new immutable conversion evidence folder; never send private project contents to Maestro. If settings cannot be read by native tool, ask owner for exact previous text. Do not invent it.",
        "Prepare the universal instruction; preserve all project-specific restrictions by retaining them locally/in settings. Review old fixed protocol paths in local documents; treat as historical pointers, not live dependencies. If a local rule still requires development Library and cannot be reconciled without changing protected data, stop.",
        "Apply only the instruction in the exact ChatGPT Project through an authorized supported settings interface; otherwise give owner the complete text for manual insertion. Do not claim it has been applied.",
        "Verify in a fresh chat with no development Library access: exact same pin, all inherited documents via Maestro, native branch listing and read-only status, unchanged inventory/history/data/rights. Save distinct pre/post evidence and readback; report incomplete if settings or invariants are unverified.",
    ]
    if rollback:
        steps=[
            "Confirm explicit owner approval and exact prior conversion receipt for this project. Check current pin; never change it on rollback.",
            "Read the original saved instructions and verify they correspond to the current project and unchanged pin. If pin changed since conversion or original unavailable, stop for owner decision.",
            "Restore only the exact previous settings text via supported settings interface or owner manual action. Do not change Library state, pin, branches, history, data or permissions.",
            "Verify settings readback, original source availability, same pin and unchanged project inventory. Save a new rollback receipt without deleting conversion evidence. If settings are not verified, report rollback pending.",
        ]
    return {"status":"CLIENT_ACTION_REQUIRED","intent":"PROJECT_CONVERT_ROLLBACK" if rollback else "PROJECT_CONVERT_TO_MAESTRO",
            "project_root":root,"adopted_version":adopted_version,"protocol":release,
            "executed":False,"settings_changed":False,"pin_changed":False,"readback_confirmed":False,
            "storage":"chatgpt_library","project_instructions":None if rollback else template,
            "client_steps":steps,"message":"Client-mediated plan only. Native settings access is not supplied by Maestro."}
