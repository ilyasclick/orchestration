"""Guarded HTTP rename. Provider compatibility is not live-verified."""
from __future__ import annotations
import json,re,time,unicodedata,os
from pathlib import Path
import orchvoice_core as core
import voice_dispatch_slots as slots
from voice_http_transport import Client,HttpFailure,safe_exception
PID=r"g-p-[0-9a-f]{32}"
CID=r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
URL=re.compile(r"https://chatgpt\.com/g/("+PID+r")/c/("+CID+r")")
ID=re.compile(r"[A-Za-z0-9_-]{8,64}")
FIELDS={"action","task_id","url","project_id","chat_id","expected_title","new_title","expected_marker","owner_approval_ref"}
TERMINAL={"DONE","CANCELLED_BY_OWNER","FAILED_NO_SIDE_EFFECT"}
class RenameBlocked(RuntimeError):pass
def validate(op):
    if not isinstance(op,dict) or op.get("action")!="rename" or set(op)-FIELDS:
        raise RenameBlocked("INVALID_RENAME_FIELDS")
    m=URL.fullmatch(op.get("url") or "")
    if not m or m.groups()!=(op.get("project_id"),op.get("chat_id")):
        raise RenameBlocked("EXACT_PROJECT_CHAT_URL_REQUIRED")
    if not ID.fullmatch(op.get("task_id") or ""):
        raise RenameBlocked("INVALID_TASK_ID")
    for key in ("expected_title","new_title"):
        s=op.get(key)
        if (not isinstance(s,str) or not 1<=len(s)<=160 or s!=s.strip()
                or any(unicodedata.category(ch).startswith("C") for ch in s)):
            raise RenameBlocked("INVALID_EXACT_TITLE")
    marker=op.get("expected_marker")
    if marker is not None and (not isinstance(marker,str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,120}",marker)):
        raise RenameBlocked("INVALID_MARKER")
    approval=op.get("owner_approval_ref")
    if "owner_approval_ref" in op and (not isinstance(approval,str) or not 1<=len(approval)<=240 or approval!=approval.strip() or any(unicodedata.category(ch).startswith("C") for ch in approval)):
        raise RenameBlocked("EXPLICIT_OWNER_APPROVAL_REF_REQUIRED")
    return m.groups()
def identity(op):
    validate(op)
    body={"schema":"orchvoice-rename-intent-v1",**{k:op.get(k) for k in sorted(FIELDS-{"task_id"})}}
    digest=core.sha256_bytes(core.canonical_json(body))
    return "i_"+digest[:48],digest
def key(op):
    intent,digest=identity(op)
    return {**op,"target_url":op["url"],"intent_id":intent,"payload_sha256":digest}
def snapshot(c,op):
    pid,cid=validate(op)
    if c.project(pid).get("project_id")!=pid:raise RenameBlocked("PROJECT_ID_MISMATCH")
    listing=c.chats(pid)
    if listing.get("status")!="OK" or listing.get("complete") is not True or listing.get("project_id")!=pid:
        raise RenameBlocked("INCOMPLETE_PROJECT_LIST")
    rows=listing.get("chats")
    if not isinstance(rows,list) or len({x.get("chat_id") for x in rows})!=len(rows):
        raise RenameBlocked("DUPLICATE_OR_INVALID_CHAT_ID")
    matches=[x for x in rows if x.get("chat_id")==cid]
    if len(matches)!=1 or matches[0].get("project_id")!=pid or matches[0].get("url")!=op["url"]:
        raise RenameBlocked("ACTIVE_MEMBERSHIP_UNVERIFIED")
    doc=c._read_conversation(cid,2)
    if (not isinstance(doc,dict) or doc.get("conversation_id")!=cid or doc.get("gizmo_id")!=pid
        or doc.get("conversation_template_id") not in (None,pid) or doc.get("is_archived") is not False
        or doc.get("is_read_only") is True or not isinstance(doc.get("title"),str)
        or not isinstance(doc.get("messages"),list) or not isinstance(doc.get("current_node"),str)):
        raise RenameBlocked("EXACT_CHAT_DETAIL_MISMATCH")
    title=doc["title"]
    if matches[0].get("title")!=title:raise RenameBlocked("LIST_DETAIL_TITLE_MISMATCH")
    norm=lambda v:" ".join(v.casefold().split())
    if sum(isinstance(x.get("title"),str) and norm(x["title"])==norm(title) for x in rows)>1 and not op.get("expected_marker"):
        raise RenameBlocked("DUPLICATE_TITLE_REQUIRES_MARKER")
    marker=op.get("expected_marker")
    if marker:
        token=re.compile(r"(?<![A-Za-z0-9_-])"+re.escape(marker)+r"(?![A-Za-z0-9_-])")
        def match(m):
            if not isinstance(m,dict) or (m.get("author") or {}).get("role")!="user":return False
            content=m.get("content") or {}
            return content.get("content_type")=="text" and any(isinstance(p,str) and token.search(p) for p in content.get("parts",[]))
        if not any(match(m) for m in doc["messages"]):
            doc2=c._read_conversation(cid,4)
            if any(doc2.get(k)!=doc.get(k) for k in ("conversation_id","gizmo_id","conversation_template_id","title","is_archived","current_node")) or not any(match(m) for m in doc2.get("messages",[])):
                raise RenameBlocked("EXPECTED_MARKER_NOT_FOUND")
    return {"project_id":pid,"chat_id":cid,"url":op["url"],"title":title,"gizmo_id":doc["gizmo_id"],
            "template_id":doc.get("conversation_template_id"),"template_present":"conversation_template_id" in doc,
            "is_archived":False,"active_list_complete":True}
def preflight(op,c):
    before=snapshot(c,op)
    if before["title"] not in (op["expected_title"],op["new_title"]):
        raise RenameBlocked("EXPECTED_TITLE_MISMATCH")
    return before
def proof(op,before,c):
    after=snapshot(c,op)
    if after["title"]!=op["new_title"] or any(after[k]!=before[k] for k in before if k!="title"):
        raise RenameBlocked("POSTCONDITION_UNVERIFIED")
    p={**after,"verified":True,"task_id":op["task_id"],"payload_sha256":identity(op)[1],"readback_at":time.time()}
    p["sha256"]=core.sha256_bytes(core.canonical_json(p))
    return p
def target_chat(url):
    return core.canonical_target_identity(url or "").split(":")[-1] if str(url or "").startswith("https://chatgpt.com/g/") and "/c/" in str(url) else None
def conflict(op,records,states,require_queue=False,include_state=True,only_if_rename=False):
    """Caller holds the queue lock. Cross-project aliases are compared by Chat ID."""
    tid=op["task_id"];cid=target_chat(op.get("url"))
    own=0
    for r in records:
        other=r["operation"];ot=r["task_id"]
        if ot==tid:
            if other!=op:raise RenameBlocked("TASK_RECEIPT_CONFLICT")
            own+=1;continue
        if only_if_rename and other.get("action")!="rename":continue
        if states.get(ot) in TERMINAL:continue
        url=other.get("url")
        if not url and other.get("from_task_id"):
            p=core.state_path(other["from_task_id"])
            if p.is_file():url=json.loads(p.read_text()).get("new_chat_url")
            if not url and r.get("project_url")==f"https://chatgpt.com/g/{op.get('project_id')}/project":
                raise RenameBlocked("UNRESOLVED_DEPENDENT_TARGET")
        if cid and target_chat(url)==cid:raise RenameBlocked("PENDING_TASK_ON_CHAT")
    if require_queue and own!=1:raise RenameBlocked("DURABLE_QUEUE_RECORD_REQUIRED")
    if not require_queue and own:raise RenameBlocked("QUEUED_TASK_REQUIRES_BATCH")
    if not include_state:return
    for p in core.STATE_ROOT.glob("*.json"):
        if p.stem==tid:continue
        s=json.loads(p.read_text())
        if only_if_rename and s.get("action")!="rename":continue
        if cid and target_chat(s.get("target_url"))==cid and core.derive_task_disposition(s,s.get("action","")) in ("RUNNING","NEEDS_RECONCILIATION"):
            raise RenameBlocked("PRIOR_UNRESOLVED_CHAT_INTENT")
    for p in core.LEDGER_ROOT.glob("*.jsonl"):
        events=core._ledger_events(p)
        if not events:continue
        s=events[-1]
        if s.get("task_id")==tid:continue
        if only_if_rename and s.get("action")!="rename":continue
        if cid and target_chat(s.get("target_url"))==cid and s.get("status") in ("CLAIMED","ACTION_MAY_HAVE_OCCURRED","SEND_MAY_HAVE_OCCURRED","DELIVERY_UNKNOWN","RESULT_UNKNOWN","RETRY_AUTHORIZED"):
            raise RenameBlocked("PRIOR_UNRESOLVED_CHAT_LEDGER")
def check_conflict(op,queue_worker=False,only_if_rename=False):
    import voice_task_queue as q
    rows=q._read_records(include_archive=False)
    conflict(op,rows,q._visible_task_states(rows),queue_worker,only_if_rename=only_if_rename)
def persist(path,row,event,**changes):
    core.record_task_event(row,event,updated_at=time.time(),**changes)
    core.atomic_json(path,row)
    fd=os.open(path.parent,os.O_RDONLY)
    try:os.fsync(fd)
    finally:os.close(fd)
    if json.loads(path.read_text())!=row:raise RuntimeError("RENAME_STATE_READBACK_FAILED")
def error(exc,stage=None):
    return {"error":str(exc) if isinstance(exc,RenameBlocked) else getattr(exc,"category",type(exc).__name__),
            "http_status":getattr(exc,"code",None),
            "diagnostic":getattr(exc,"diagnostic",None) or safe_exception(exc,stage)}
def _provider_write(client, cid, title):
    # Same title-only request shape as Triage 1.1.0; no new session or retry.
    if not re.fullmatch(CID,cid):
        raise RenameBlocked("INVALID_CHAT_ID")
    status,_ = client.req("PATCH", f"/backend-api/conversation/{cid}", {"title": title},
                          expected=(200,204),return_status=True)
    return status

def result_proof(op,source,status=None):
    p={"schema":"orchvoice-rename-evidence-v2","source":source,"verified":True,
       "task_id":op["task_id"],"payload_sha256":identity(op)[1],
       "url":op["url"],"project_id":op["project_id"],"chat_id":op["chat_id"],
       "title":op["new_title"],"http_status":status,"observed_at":time.time(),
       "independent_readback":source=="RECONCILE_DETAIL_GET"}
    p["sha256"]=core.sha256_bytes(core.canonical_json(p))
    return p

def reconcile_detail(op,c):
    pid,cid=validate(op)
    # One explicit GET, not a list or retry loop.
    status,doc=c.req("GET",f"/backend-api/conversations/{cid}?include_has_versions=false&num_turns=2",
                     expected=(200,),return_status=True)
    if (not isinstance(doc,dict) or doc.get("conversation_id")!=cid
            or doc.get("gizmo_id")!=pid or doc.get("title")!=op["new_title"]):
        raise RenameBlocked("POSTCONDITION_UNVERIFIED")
    return result_proof(op,"RECONCILE_DETAIL_GET",status)

def execute_rename(op,dry=False,client=None,write=None,queue_worker=False,reconcile=False):
    """Caller owns shared account/target dispatch lock. Reconcile is GET-only."""
    info=key(op);tid=op["task_id"];intent=info["intent_id"];path=core.state_path(tid)
    if dry:return {**info,"status":"QUEUED","last_event":"VALIDATED_ONLY","provider_mutations":0}
    import voice_task_queue as q
    with q._locked():
        prior=json.loads(path.read_text()) if path.is_file() else None
        if prior is not None:
            if any(prior.get(k)!=v for k,v in info.items()):raise RenameBlocked("TASK_RECEIPT_CONFLICT")
            if not reconcile:return prior
            if prior["status"]!="NEEDS_RECONCILIATION":return prior
        elif reconcile:raise RenameBlocked("ORIGINAL_RECEIPT_REQUIRED")
        row=prior or {"schema":"orchvoice-rename-candidate-v1",**info,"transport":"CWA_DIRECT_HTTP","fallback_used":False}
        if reconcile:
            ledger=core.current_intent(intent)
            if (not ledger or ledger.get("task_id")!=tid or ledger.get("payload_sha256")!=info["payload_sha256"]
                or ledger.get("status") not in ("ACTION_MAY_HAVE_OCCURRED","RESULT_UNKNOWN","RENAMED")
                or row.get("patch_attempt_max")!=1):
                raise RenameBlocked("ORIGINAL_ARM_UNVERIFIED")
            ledger_path,_=core._ledger_paths(intent)
            armed=[e for e in core._ledger_events(ledger_path) if e.get("status")=="ACTION_MAY_HAVE_OCCURRED"]
            if len(armed)!=1 or (armed[0].get("details") or {}).get("rename_operation")!=op:
                raise RenameBlocked("ORIGINAL_ARM_UNVERIFIED")
            if slots.cooldown():return dict(row,reconciliation_error="RATE_LIMIT_PAUSE")
            try:
                # Recover a durable successful ledger ACK locally after a crash.
                p=(ledger.get("details") or {}).get("proof") if ledger["status"]=="RENAMED" else None
                if not core.rename_proof_matches(p,info):
                    p=reconcile_detail(op,client or Client())
                if ledger["status"]!="RENAMED":core.update_intent(intent,tid,"RENAMED",proof=p)
                if p.get("schema")=="orchvoice-rename-evidence-v2":
                    persist(path,row,"RENAMED",rename_evidence=p,error=None)
                else:
                    persist(path,row,"RENAMED",title_readback=p,error=None)
            except Exception as exc:
                return dict(row,reconciliation_error=error(exc,"rename_reconcile"))
            return row
        # Injected clients and writers must be paired; production uses the existing CWA transport.
        try:
            check_conflict(op,queue_worker=queue_worker)
            if slots.cooldown():raise RenameBlocked("RATE_LIMIT_PAUSE")
            if client is None and write is None:
                client=Client()
                write=lambda cid,title: _provider_write(client,cid,title)
            elif client is None or write is None:
                raise RenameBlocked("INCOMPLETE_RENAME_ADAPTER")
        except Exception as exc:
            persist(path,row,"FAILED_PRE_SUBMIT",not_submitted_proven=True,patch_attempt_max=0,**error(exc))
            return row
        if not core.claim_intent(intent,tid,"rename",info["payload_sha256"],op["url"]).get("claimed"):
            persist(path,row,"BLOCKED_DUPLICATE",not_submitted_proven=True,patch_attempt_max=0,error="INTENT_ALREADY_CLAIMED");return row
        persist(path,row,"ACTION_MAY_HAVE_OCCURRED",rename_action_armed_at=time.time(),patch_attempt_max=1,
                target_basis="CALLER_VERIFIED_EXACT_ID",preflight_http_performed=False)
        core.update_intent(intent,tid,"ACTION_MAY_HAVE_OCCURRED",stage="rename_write_arm",rename_operation=op)
        try:
            status=write(op["chat_id"],op["new_title"])
            if type(status) is not int or status not in (200,204):
                raise RenameBlocked("PATCH_ACK_UNVERIFIED")
        except Exception as exc:
            failure=error(exc,"rename_write")
            code=failure["http_status"]
            if code==429:slots.pause_on_rate_limit(429,slots.retry_after_seconds(exc))
            core.update_intent(intent,tid,"RESULT_UNKNOWN",reason="PATCH_ACK_UNKNOWN")
            persist(path,row,"RESULT_UNKNOWN",write_response_error=failure,**failure)
            # Unknown transport outcome: one read-only check, never another PATCH.
            # A definite client rejection (including 429) is left for explicit reconciliation.
            if not (isinstance(code,int) and 400<=code<500):
                try:
                    p=reconcile_detail(op,client)
                    core.update_intent(intent,tid,"RENAMED",proof=p)
                    persist(path,row,"RENAMED",rename_evidence=p,post_patch_get_performed=True,error=None)
                except Exception as read_error:
                    if core.current_intent(intent).get("status")!="RENAMED":
                        persist(path,row,"RESULT_UNKNOWN",post_patch_get_performed=True,
                                reconciliation_error=error(read_error,"rename_reconcile"))
                    else:raise
            return row
        # Do not convert a locally failed receipt write into a second provider call.
        p=result_proof(op,"PATCH_HTTP_ACK",status)
        core.update_intent(intent,tid,"RENAMED",proof=p)
        persist(path,row,"RENAMED",rename_evidence=p,post_patch_get_performed=False,error=None)
        return row
def run_guarded(op,**kw):
    if kw.get("dry"):return execute_rename(op,**kw)
    with slots.claim(op) as slot:
        if slot["blocked"]:return slots.blocked_receipt(op,slot["blocked"])
        result=execute_rename(op,**kw)
        slots.note_result(result)
        return result
