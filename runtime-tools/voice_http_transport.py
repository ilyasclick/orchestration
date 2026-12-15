#!/usr/bin/env python3
"""HTTP-first OrchVoice API. The authenticated CWA client is the sole primary channel.

This module never connects to CDP, the browser UI, or a tour cursor. The old
browser lifecycle remains installed for an explicitly selected fallback.
"""
from __future__ import annotations
import fcntl
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

ROOT=Path(os.environ.get("ORCHVOICE_BASE","/var/lib/orch-voice"))
sys.path.insert(0,str(ROOT/"tools"))
import orchvoice_core as core

PID=re.compile(r"^g-p-[a-f0-9]{32}$")
CID=re.compile(r"^[a-f0-9-]{16,64}$")
PURL=re.compile(r"^https://chatgpt\.com/g/(g-p-[a-f0-9]{32})(?:-[a-z0-9-]+)?/project/?$")
CURL=re.compile(r"^https://chatgpt\.com/g/(g-p-[a-f0-9]{32})(?:-[a-z0-9-]+)?/c/([a-f0-9-]{16,64})$")
PROXY=os.environ.get("ORCHVOICE_CWA_PROXY","socks5h://vpn.tdrezerv.com:19083")
AUTH=Path(os.environ.get("ORCHVOICE_CWA_AUTH_FILE", str(ROOT / ".config/chatgpt-web-adapter/auth_data.json")))
NODE="/usr/local/bin/node"
BACKEND="https://chatgpt.com/backend-api"

def safe_exception(exc,stage=None):
    """Diagnostic metadata only: no exception text, source lines, locals or HTTP bodies."""
    allowed_attributes={"req","_json_request","_build_headers","_run_curl","_build_curl_command",
        "_update_cookies_from_text","_write_debug_trace","_trace_bytes_repr","_sanitize_headers_mapping",
        "_sanitize_header_lines","auth","cookies","base_headers","accessToken","get","items","decode",
        "encode","headers","status_code","response","upper","splitlines","strip","name","c"}
    chain=[]
    seen=set()
    while exc is not None and id(exc) not in seen and len(chain)<4:
        seen.add(id(exc))
        item={"exception_class":type(exc).__name__}
        if isinstance(exc,AttributeError):
            name=getattr(exc,"name",None)
            item["missing_attribute"]=name if name in allowed_attributes else "UNAVAILABLE_OR_REDACTED"
            obj=getattr(exc,"obj",None)
            if obj is not None:item["object_type"]=type(obj).__name__
        frames=[]
        tb=exc.__traceback__
        while tb is not None:
            frame=tb.tb_frame
            frames.append({"file":Path(frame.f_code.co_filename).name,"function":frame.f_code.co_name,"line":tb.tb_lineno})
            tb=tb.tb_next
        item["frames"]=frames[-8:]
        chain.append(item)
        exc=exc.__cause__
    return {"stage":stage,"exception_chain":chain}

class HttpFailure(RuntimeError):
    def __init__(self,stage,code=None,category="HTTP_ERROR"):
        super().__init__(f"{category} at {stage}"+(f" HTTP_{code}" if code else ""))
        self.stage=stage
        self.code=code
        self.category=category

class Client:
    def __init__(self,client=None):
        if client is None:
            for key in ("HTTPS_PROXY","https_proxy","ALL_PROXY","all_proxy"):
                os.environ[key]=PROXY
            os.environ["NO_PROXY"]=os.environ["no_proxy"]="localhost,127.0.0.1"
            from chatgpt_web_adapter import BrowserlessHTTPClient
            from chatgpt_web_adapter.web_session import bootstrap_web_session
            self.c=BrowserlessHTTPClient(auth_file=AUTH,node_bin=NODE,timeout=45)
            if not bootstrap_web_session(self.c):
                raise HttpFailure("auth",category="AUTH_UNAVAILABLE")
        else:
            self.c=client

    def req(self,method,path,payload=None,expected=(200,),*,return_status=False):
        if method.upper()=="DELETE" or (isinstance(payload,dict) and "is_visible" in payload):
            raise ValueError("CHAT_DELETE_USER_UI_ONLY")
        if not path.startswith("/backend-api/") or "//" in path or "\\" in path:
            raise ValueError("INVALID_INTERNAL_PATH")
        stage="cwa_build_headers"
        try:
            headers=self.c._build_headers()
            stage="cwa_json_request"
            code,value=self.c._json_request(method,BACKEND+path.removeprefix("/backend-api"),
                                            payload,headers)
        except Exception as e:
            from voice_dispatch_slots import pause_on_rate_limit,retry_after_seconds
            pause_on_rate_limit(getattr(e,"status_code",None),retry_after_seconds(e))
            failure=HttpFailure(stage,getattr(e,"status_code",None),type(e).__name__)
            failure.diagnostic=safe_exception(e,stage)
            raise failure from e
        if code not in expected:
            from voice_dispatch_slots import pause_on_rate_limit
            pause_on_rate_limit(code)
            raise HttpFailure(path.split("?")[0],code)
        return (code,value) if return_status else value

    def projects(self):
        items=self.req("GET","/backend-api/pins")
        if not isinstance(items,list):
            raise HttpFailure("pins_schema",category="INVALID_PINS")
        found=[]
        for entry in items:
            if not isinstance(entry,dict) or entry.get("item_type")!="project":
                continue
            item=entry.get("item")
            g=item.get("gizmo") if isinstance(item,dict) else None
            if not isinstance(g,dict):
                raise HttpFailure("pins_schema",category="INVALID_PINNED_PROJECT")
            pid=g.get("id")
            display=g.get("display") or {}
            name=display.get("name") if isinstance(display,dict) else None
            if not PID.fullmatch(str(pid)) or not isinstance(name,str) or not name.strip() or g.get("is_archived") is True:
                raise HttpFailure("pins_schema",category="INVALID_PINNED_IDENTITY")
            found.append({"project_id":pid,"name":name,"url":f"https://chatgpt.com/g/{pid}/project","pinned_at":entry.get("pinned_at")})
        if not found or len({x["project_id"] for x in found})!=len(found):
            raise HttpFailure("pins_schema",category="EMPTY_OR_DUPLICATE_PINS")
        return {"status":"OK","transport":"CWA_DIRECT_HTTP","fallback_used":False,
                "projects":found,"count":len(found)}

    def project(self,selected):
        projects=self.projects()["projects"]
        value=str(selected or "").strip()
        m=PURL.fullmatch(value)
        if m:value=m.group(1)
        match=[p for p in projects if p["project_id"]==value]
        if not match:
            norm=lambda x:" ".join(x.casefold().replace("ё","е").split())
            exact=[p for p in projects if norm(p["name"])==norm(value)]
            match=exact if exact else [p for p in projects if len(value)>2 and norm(value) in norm(p["name"])]
        if len(match)!=1:
            raise HttpFailure("project_resolve",category="PROJECT_NOT_PINNED_OR_AMBIGUOUS")
        return match[0]

    def chats(self,pid,max_pages=100):
        if not PID.fullmatch(pid):
            raise ValueError("INVALID_PROJECT_ID")
        cursor=None
        seen_cursors=set()
        found={}
        for n in range(max_pages):
            path=f"/backend-api/gizmos/{pid}/conversations?limit=50&owned_only=false"
            if cursor:path+="&cursor="+quote(cursor,safe="")
            doc=self.req("GET",path)
            if not isinstance(doc,dict) or not isinstance(doc.get("items"),list) or "cursor" not in doc or len(doc["items"])>50:
                raise HttpFailure("project_chats",category="INVALID_LIST_PAGE")
            for c in doc["items"]:
                if not isinstance(c,dict) or not CID.fullmatch(str(c.get("id") or "")):
                    raise HttpFailure("project_chats",category="INVALID_CHAT")
                if c.get("gizmo_id") not in (None,pid) or c.get("conversation_template_id") not in (None,pid):
                    raise HttpFailure("project_chats",category="FOREIGN_CHAT")
                cid=c["id"]
                if cid in found:
                    raise HttpFailure("project_chats",category="DUPLICATE_CHAT")
                if c.get("is_archived") is True:continue
                found[cid]={"chat_id":cid,"project_id":pid,
                   "url":f"https://chatgpt.com/g/{pid}/c/{cid}",
                   "title":c.get("title") or "","updated_at":c.get("update_time")}
            nxt=doc["cursor"]
            if nxt is None:
                return {"status":"OK","transport":"CWA_DIRECT_HTTP","fallback_used":False,
                        "complete":True,"project_id":pid,"pages":n+1,"count":len(found),
                        "chats":list(found.values())}
            if not isinstance(nxt,str) or not nxt or len(nxt)>512 or nxt in seen_cursors:
                raise HttpFailure("project_chats",category="INVALID_PAGINATION_CURSOR")
            seen_cursors.add(nxt)
            cursor=nxt
        raise HttpFailure("project_chats",category="PAGINATION_LIMIT")

    def _read_conversation(self,cid,window):
        """Retry only conversation GETs returning 404, at most three attempts."""
        path=f"/backend-api/conversations/{cid}?include_has_versions=false&num_turns={window}"
        for delay in (0,2,5):
            if delay:
                time.sleep(delay)
            try:
                return self.req("GET",path)
            except HttpFailure as exc:
                if str(exc.code)!="404" or delay==5:
                    raise

    def detail(self,pid,cid,limit=10):
        """Read recent visible turns with bounded GET retries on 404, never status polling.

        The /conversations/{id} response already includes all messages from
        the requested recent turns, current_node and final end_turn markers.
        Unlike SDK get_messages(), num_turns is user turns, not node count:
        a tool-heavy turn may contain hundreds of internal nodes.
        """
        if not PID.fullmatch(pid) or not CID.fullmatch(cid):
            raise ValueError("INVALID_DETAIL_ID")
        # Keep response reading independent from the volume of tool calls.
        # Expand to four user turns only if a two-turn response has no user
        # identity; do not read the entire conversation to show latest reply.
        window=2
        doc=self._read_conversation(cid,window)
        def verify(doc):
            if not isinstance(doc,dict) or doc.get("conversation_id")!=cid or doc.get("gizmo_id")!=pid:
                raise HttpFailure("conversation_detail",category="CHAT_PROJECT_MISMATCH")
            if not isinstance(doc.get("messages"),list) or not isinstance(doc.get("current_node"),str):
                raise HttpFailure("conversation_detail",category="INVALID_MESSAGE_SCHEMA")
        verify(doc)
        def parse(doc):
            rows=[]
            for message in doc["messages"]:
                if not isinstance(message,dict):
                    continue
                author=message.get("author")
                role=author.get("role") if isinstance(author,dict) else None
                if role not in ("user","assistant"):
                    continue
                recipient=message.get("recipient")
                if role=="assistant" and recipient not in (None,"all"):
                    continue
                channel=message.get("channel")
                # Never expose analysis, tool instructions, or private thoughts.
                if role=="assistant" and channel not in (None,"final","commentary"):
                    continue
                content=message.get("content")
                if not isinstance(content,dict) or content.get("content_type")!="text":
                    continue
                parts=content.get("parts")
                if not isinstance(parts,list):
                    continue
                text="\n".join(item for item in parts if isinstance(item,str))
                if role=="assistant" and not text.strip():
                    continue
                rows.append({"role":role,"message_id":message.get("id"),
                    "text":text,"create_time":message.get("create_time"),
                    "finish_reason":"end_turn" if message.get("end_turn") is True else None,
                    "_end_turn":message.get("end_turn") is True,
                    "_channel":channel,
                    "_provider_state":message.get("status")})
            return rows
        rows=parse(doc)
        if not any(x["role"]=="user" for x in rows):
            # Recent tools/assistant can occupy a single turn. Never infer
            # a user-response pair when the last user is outside the page.
            window=4
            more=self._read_conversation(cid,window)
            verify(more)
            doc=more
            rows=parse(doc)
        user_index=max((i for i,row in enumerate(rows) if row["role"]=="user"),default=-1)
        last_user=rows[user_index] if user_index>=0 else None
        newer_assistant=[row for row in rows[user_index+1:]
                         if row["role"]=="assistant"] if user_index>=0 else []
        last_answer=(newer_assistant[-1] if newer_assistant else None)
        # Prefer the latest final answer to a trailing commentary, but only
        # for the same user turn.
        final_answers=[row for row in newer_assistant if row["_end_turn"] and
                       row["_channel"] in ("final",None)]
        if final_answers:
            last_answer=final_answers[-1]
        current=doc["current_node"]
        complete=bool(user_index>=0 and last_answer and
                      last_answer["_end_turn"] and
                      last_answer["message_id"]==current and
                      last_answer["_provider_state"]=="finished_successfully")
        answer_status=("ANSWER_READY" if complete else
                       "NO_VISIBLE_MESSAGES" if not rows else "RESPONSE_UNVERIFIED")
        def public(row):
            if row is None:return None
            return {k:v for k,v in row.items() if not k.startswith("_")}
        return {"status":"OK","transport":"CWA_DIRECT_HTTP","fallback_used":False,
            "project_id":pid,"chat_id":cid,"url":f"https://chatgpt.com/g/{pid}/c/{cid}",
            "title":doc.get("title"),"is_archived":doc.get("is_archived") is True,
            "provider_status":"completed" if complete else "UNVERIFIED_NO_STATUS_POLL",
            "response_status":answer_status,"read_window_messages":window,
            "latest_user":public(last_user),"latest_assistant":public(last_answer),
            "agent_response_text":last_answer["text"] if last_answer else None,
            "composer_display_verbatim":True,
            "messages":[public(row) for row in rows],"message_count":len(rows)}
 
    def active_contains(self,pid,cid):
        listing=self.chats(pid)
        return cid in {c["chat_id"] for c in listing["chats"]}

    def archive_patch(self,pid,cid):
        return self.req("PATCH",f"/backend-api/conversation/{cid}",{"is_archived":True},expected=(200,204),return_status=True)

def target(url):
    m=CURL.fullmatch(url or "")
    if not m:raise ValueError("INVALID_PROJECT_CHAT_URL")
    return m.groups()

def notify_fallback(method,reason,task_id=None):
    """A fallback must always be visible and recorded, never silent."""
    folder=ROOT/"fallback-events"
    folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    payload={"schema":"orchvoice-http-fallback-v1","method":method,
        "reason":reason[:160],"task_id":task_id,"fallback_used":True,
        "user_notification":"Использован резервный браузерный канал; HTTP требует диагностики.",
        "recorded_at":time.time()}
    path=folder/("fallback-"+str(time.time_ns())+".json")
    core.atomic_json(path,payload)
    if json.loads(path.read_text())!=payload:
        raise RuntimeError("FALLBACK_EVENT_READBACK_FAILED")
    return payload

def archive_proof(record,source,status):
    p={"schema":"orchvoice-archive-evidence-v2","source":source,"verified":True,
       "task_id":record["task_id"],"payload_sha256":record["payload_sha256"],
       "url":record["target_url"],"project_id":record["project_id"],"chat_id":record["chat_id"],
       "is_archived":True,"http_status":status,"observed_at":time.time(),
       "independent_readback":source=="RECONCILE_DETAIL_GET"}
    p["sha256"]=core.sha256_bytes(core.canonical_json(p))
    return p

def execute_archive(op,dry=False,client=None,reconcile=False):
    """One PATCH of known chat ID; no automatic GET or browser fallback."""
    tid=op["task_id"];pid,cid=target(op["url"])
    if op["action"]!="archive" or "delete_approved" in op:raise ValueError("ARCHIVE_ONLY")
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}",tid):raise ValueError("INVALID_TASK_ID")
    if dry:
        return {"task_id":tid,"action":"archive","last_event":"VALIDATED_ONLY","status":"QUEUED"}
    path=core.state_path(tid)
    intent,digest=core.operation_identity("archive",op["url"],None,op.get("expected_marker"),op.get("expected_title"))
    bound={"task_id":tid,"action":"archive","target_url":op["url"],"intent_id":intent,"payload_sha256":digest}
    if path.exists():
        record=json.loads(path.read_text())
        if any(record.get(k)!=v for k,v in bound.items()):raise RuntimeError("TASK_RECEIPT_CONFLICT")
        if not reconcile:return record
        if record.get("schema")!="orchvoice-http-archive-v2" or core.derive_task_disposition(record,"archive")!="NEEDS_RECONCILIATION" or record.get("patch_attempt_max")!=1:
            return record
    else:
        if reconcile:raise RuntimeError("ORIGINAL_RECEIPT_REQUIRED")
        record={"schema":"orchvoice-http-archive-v2",**bound,"project_id":pid,"chat_id":cid,
                "transport":"CWA_DIRECT_HTTP","fallback_used":False}
    def persist(event,**changes):
        core.record_task_event(record,event,updated_at=time.time(),**changes)
        core.atomic_json(path,record)
        import os
        fd=os.open(path.parent,os.O_RDONLY)
        try:os.fsync(fd)
        finally:os.close(fd)
        if json.loads(path.read_text())!=record:raise RuntimeError("ARCHIVE_STATE_READBACK_FAILED")
    if reconcile:
        ledger=core.current_intent(intent)
        lp,_=core._ledger_paths(intent)
        armed=[e for e in core._ledger_events(lp) if e.get("task_id")==tid and e.get("status")=="ACTION_MAY_HAVE_OCCURRED"]
        if (not ledger or any(ledger.get(k)!=v for k,v in bound.items() if k!="intent_id")
            or ledger.get("status") not in ("ACTION_MAY_HAVE_OCCURRED","RESULT_UNKNOWN","ARCHIVED")
            or len(armed)!=1 or (armed[0].get("details") or {}).get("archive_operation")!=op):
            raise RuntimeError("ORIGINAL_ARCHIVE_ARM_UNVERIFIED")
        p=(ledger.get("details") or {}).get("proof") if ledger["status"]=="ARCHIVED" else None
        if not core.archive_proof_matches(p,record):
            try:
                c=client or Client()
                status,doc=c.req("GET",f"/backend-api/conversations/{cid}?include_has_versions=false&num_turns=2",expected=(200,),return_status=True)
                if not isinstance(doc,dict) or doc.get("conversation_id")!=cid or doc.get("gizmo_id")!=pid or doc.get("is_archived") is not True:
                    raise HttpFailure("archive_reconcile",category="ARCHIVE_NOT_CONFIRMED")
                p=archive_proof(record,"RECONCILE_DETAIL_GET",status)
            except Exception as exc:
                return dict(record,reconciliation_error=safe_exception(exc,"archive_reconcile"))
        if ledger["status"]!="ARCHIVED":core.update_intent(intent,tid,"ARCHIVED",proof=p)
        persist("ARCHIVED",archive_evidence=p,archive_action_performed=True,error=None)
        return record
    try:
        c=client or Client()
    except Exception as exc:
        persist("FAILED_PRE_SUBMIT",not_submitted_proven=True,patch_attempt_max=0,error=type(exc).__name__)
        return record
    claim=core.claim_intent(intent,tid,"archive",digest,op["url"])
    if not claim.get("claimed"):
        persist("BLOCKED_DUPLICATE",not_submitted_proven=True,patch_attempt_max=0,error="INTENT_ALREADY_CLAIMED")
        return record
    persist("ARCHIVE_MAY_HAVE_OCCURRED",archive_action_armed_at=time.time(),patch_attempt_max=1,
            target_basis="CALLER_VERIFIED_EXACT_ID",preflight_http_performed=False)
    core.update_intent(intent,tid,"ACTION_MAY_HAVE_OCCURRED",stage="http_archive_patch",archive_operation=op)
    try:
        status,_=c.archive_patch(pid,cid)
        if type(status) is not int or status not in (200,204):raise HttpFailure("archive_patch",status,category="PATCH_ACK_UNVERIFIED")
    except Exception as exc:
        core.update_intent(intent,tid,"RESULT_UNKNOWN",reason="PATCH_ACK_UNKNOWN")
        persist("RESULT_UNKNOWN",http_status=getattr(exc,"code",None),error=type(exc).__name__,
                diagnostic=safe_exception(exc,"archive_patch"),post_patch_get_performed=False)
        return record
    p=archive_proof(record,"PATCH_HTTP_ACK",status)
    core.update_intent(intent,tid,"ARCHIVED",proof=p)
    persist("ARCHIVED",archive_evidence=p,archive_action_performed=True,post_patch_get_performed=False,error=None)
    return record
