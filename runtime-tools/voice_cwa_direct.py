#!/usr/bin/env python3
"""Send through the stock chatgpt-web-adapter BrowserlessHTTPClient.

CWA.send() performs the single POST; preflight uses GET, no post-send status GET.
No browser, DOM, custom message-text comparisons, fallback or resend.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import orchvoice_core as core
import voice_cwa_profile as cwa_profile

BASE=Path(os.environ.get("ORCHVOICE_BASE","/var/lib/orch-voice"))
PYTHON=BASE/"direct-http-venv/bin/python"
NODE=Path("/usr/local/bin/node")
AUTH=Path(os.environ.get("ORCHVOICE_CWA_AUTH_FILE",
             str(BASE/".config/chatgpt-web-adapter/auth_data.json")))
PROXY=os.environ.get("ORCHVOICE_CWA_PROXY","socks5h://vpn.tdrezerv.com:19083")
CHAT=re.compile(r"^https://chatgpt\.com/g/(g-p-[a-f0-9]{32})(?:-[a-z0-9-]+)?/c/([a-f0-9-]{16,64})$")
VALID_STATUS={"completed","running","user_last_message","tool_running",
              "tool_calling","awaiting_tool_approval"}

def rejected(op, reason):
    return {"schema":"orchvoice-cwa-direct-v1","task_id":op["task_id"],
            "action":op["action"],"target_url":op["url"],
            "status":"FAILED_NO_SIDE_EFFECT","last_event":"FAILED_PRE_SUBMIT",
            "not_submitted_proven":True,"delivery_verified":False,
            "durable_chat_url_verified":False,"error":reason,
            "transport":"CWA_DIRECT_HTTP"}

def sdk_worker():
    phase="input"
    try:
        from chatgpt_web_adapter import BrowserlessHTTPClient
        import chatgpt_web_adapter.browserless_http as browserless_http
        if os.environ.get("ORCHVOICE_FAST_SDK_MAX_STREAM"):
            import chatgpt_web_adapter.browserless_http as http
            http.STREAM_POST_MAX_TIME_SECONDS=120
            http.STREAM_POST_LOW_SPEED_TIME_SECONDS=30
        data=json.load(sys.stdin)
        phase="client_init"
        from voice_project_continuation import validate_intent, attach_verified, ScopeGuard, scoped_client
        from chatgpt_web_adapter.web_session import bootstrap_web_session
        from voice_http_transport import Client
        validate_intent(data)
        protocol_module=BASE/"cache"/"chatgpt-web-adapter"/browserless_http.MODULE_HASH/"integrity-module.js"
        c=scoped_client(BrowserlessHTTPClient,data)(auth_file=AUTH,node_bin=str(NODE),protocol_module=protocol_module)
        phase="project_preflight"
        if not bootstrap_web_session(c):
            raise RuntimeError("PROJECT_AUTH_UNAVAILABLE")
        conversation=attach_verified(Client(c),data["project_id"],data["conversation_id"])
        guard=ScopeGuard(data,conversation.parent_message_id)
        c.guard=guard
        media_items=None
        attachments=data.get("attachments") or []
        media_paths=data.get("media_paths") or []
        if attachments or media_paths:
            if len(attachments)!=len(media_paths) or not attachments:
                raise RuntimeError("INVALID_ATTACHMENT_INTENT")
            from voice_library_files import validate_upload_absolute
            import hashlib
            media_items=[]
            for media_path,metadata in zip(media_paths,attachments):
                source,checked=validate_upload_absolute(media_path,metadata)
                raw=source.read_bytes()
                if len(raw)!=checked["size_bytes"] or hashlib.sha256(raw).hexdigest()!=checked["sha256"]:
                    raise RuntimeError("UPLOAD_SOURCE_CHANGED")
                media_items.append((raw,checked["file_name"]))
            original_upload=c._upload_media_files
            def capture_upload(media):
                if guard.uploaded_files is not None:
                    raise RuntimeError("DUPLICATE_FILE_UPLOAD_BLOCKED")
                uploaded=original_upload(media)
                guard.uploaded_files=uploaded
                return uploaded
            c._upload_media_files=capture_upload
        phase="send"
        profile=cwa_profile.resolve_profile(data)
        from voice_fast_progress import make_callback
        response=c.send(data["instruction"],conversation=conversation,
                        model=profile["model"],reasoning_effort=profile["reasoning_effort"],
                        media=media_items,
                        on_event=make_callback(task_id=data["task_id"],
                            project_id=data["project_id"],
                            expected_cid=data["conversation_id"],action="send_chat"))
        req=response.request
        sent_model=getattr(req,"sent_model",None)
        sent_effort=getattr(req,"sent_reasoning_effort",None)
        settings_sent_verified=(sent_model==profile["model"] and
             sent_effort==cwa_profile.sent_effort(profile["reasoning_effort"]))
        cid=getattr(response.conversation,"conversation_id",None)
        if cid!=data["conversation_id"]:
            raise ValueError("ConversationIdentityMismatch")
        # The parent confirms delivery from durable POST/SSE evidence.
        # No post-send GET or waiting for assistant completion.
        uploaded_files=[]
        for item in (guard.uploaded_files or []):
            if isinstance(item,dict):
                uploaded_files.append({k:item.get(k) for k in ("file_id","file_name","file_size","mime_type") if item.get(k) is not None})
        result={"confirmed":False,"conversation_id":cid,
                "provider_status":"SDK_STREAM_RETURNED",
                "settings_sent_verified":settings_sent_verified,
                "sent_model":sent_model,"sent_reasoning_effort":sent_effort,
                "observed_model":getattr(req,"observed_model",None),
                "observed_reasoning_effort":getattr(req,"observed_reasoning_effort",None),
                "uploaded_files":uploaded_files}
    except Exception as e:
        from voice_http_error import classify, prepare_failure, rate_failure
        if phase=="send" and isinstance(e,RuntimeError) and str(e)=="ORCHVOICE_POST_ACK_CLOSED":
            result={"confirmed":False,"provider_status":"SDK_LOCAL_ACK_CLOSE"}
        else:
            result={"confirmed":False,**classify(e,phase)}
            if phase=="send":
                count=getattr(c.guard,"posts",None)
                if type(count) is int:result["observed_final_post_count"]=count
            if phase=="send":
                result.update(prepare_failure(e,getattr(c.guard,"posts",None)))
                result.update(rate_failure(e,getattr(c.guard,"posts",None)))
        if type(e).__name__ == "RouteRejected":
            result["route_reject_code"] = str(e)[:96]
        active_guard=locals().get("guard")
        if active_guard is not None and active_guard.uploaded_files:
            result["uploaded_files"]=[{k:item.get(k) for k in ("file_id","file_name","file_size","mime_type") if item.get(k) is not None}
                                      for item in active_guard.uploaded_files if isinstance(item,dict)]
        if phase in ("input","client_init","project_preflight"):
            result["not_submitted_proven"]=True
            result.update(rate_failure(e,0))
    print(json.dumps(result,ensure_ascii=False))
    return 0

def execute_send(op,dry=False):
    action=op["action"]
    if action not in ("send_chat","send_project"):
        raise ValueError("CWA supports only send operations")
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}",op["task_id"]):
        raise ValueError("Invalid task_id")
    if not isinstance(op.get("instruction"),str) or not op["instruction"].strip():
        raise ValueError("Invalid instruction")
    profile=cwa_profile.resolve_profile(op)
    if action=="send_project":
        from voice_cwa_project import execute_send as project_send
        return project_send(op,dry=dry)
    m=CHAT.fullmatch(op.get("url",""))
    if not m:
        return rejected(op,"INVALID_PROJECT_CHAT_URL")
    if not PYTHON.is_file() or not NODE.is_file():
        return rejected(op,"CWA_RUNTIME_MISSING")
    if not AUTH.is_file() or AUTH.stat().st_size==0:
        return rejected(op,"CWA_AUTH_FILE_MISSING")
    if dry:
        return {"task_id":op["task_id"],"action":action,"last_event":"DRY_RUN_DONE",
                "status":"QUEUED","transport":"CWA_DIRECT_HTTP"}

    task,url=op["task_id"],op["url"]
    intent,digest=cwa_profile.send_identity(op)
    path=core.state_path(task)
    identity={"task_id":task,"action":action,"target_url":url,
              "intent_id":intent,"payload_sha256":digest}
    if path.is_file():
        old=json.loads(path.read_text())
        if any(old.get(k)!=v for k,v in identity.items()):
            raise RuntimeError("TASK_RECEIPT_CONFLICT")
        return old
    record={"schema":"orchvoice-cwa-direct-v1","transport":"CWA_DIRECT_HTTP",
            **identity,**profile,"delivery_verified":False,
            "durable_chat_url_verified":False,
            "cleanup_invariant":"NOT_APPLICABLE_PERSISTENT_TARGET"}
    def persist(event,**changes):
        core.record_task_event(record,event,updated_at=time.time(),**changes)
        core.atomic_json(path,record)

    claim=core.claim_intent(intent,task,action,digest,url)
    if not claim.get("claimed"):
        persist("BLOCKED_DUPLICATE",error="INTENT_ALREADY_CLAIMED")
        return record
    persist("CLAIMED")
    from voice_fast_submit import cooldown
    if cooldown():
        core.update_intent(intent,task,"FAILED_PRE_SUBMIT",reason="RATE_LIMIT_PAUSE")
        persist("FAILED_PRE_SUBMIT",not_submitted_proven=True,error="RATE_LIMIT_PAUSE")
        return record
    from voice_http_error import known_limit,remember_limit
    if known_limit(url):
        reason="CONVERSATION_LIMIT_REACHED"
        core.update_intent(intent,task,"FAILED_PRE_SUBMIT",reason=reason)
        persist("FAILED_PRE_SUBMIT",not_submitted_proven=True,error=reason,
                cwa_observation={"error_diagnostic":reason,"error_evidence":"PREVIOUS_VERIFIED_SDK_RESPONSE","provider_post_performed":False})
        return record
    # Persist the possible write before invoking the library. Never retry it.
    persist("SEND_MAY_HAVE_OCCURRED",click_attempt_started_at=time.time())
    core.update_intent(intent,task,"SEND_MAY_HAVE_OCCURRED",stage="cwa_direct_http")

    from voice_fast_submit import submit
    try:
        result=submit(op,Path(__file__).resolve(),
                      {"conversation_id":m.group(2),"project_id":m.group(1),
                       "task_id":task,"action":action,"url":url,"intent_id":intent,
                       "payload_sha256":digest,"attempt_started_at":record["click_attempt_started_at"],
                       "instruction":op["instruction"],
                       "attachments":op.get("attachments",[]),
                       "media_paths":op.get("media_paths",[]),**profile},
                      record["click_attempt_started_at"])
    except Exception as e:
        from voice_http_error import diagnostic_metadata
        result={"confirmed":False,"error_class":type(e).__name__,
                "error_context":diagnostic_metadata(e)}
    record["cwa_observation"]={k:result.get(k) for k in
            ("confirmed","conversation_id","provider_status","message_id","node_id","error_class",
             "error_phase","error_status_code","error_request_stage","error_endpoint",
             "error_diagnostic","error_evidence","error_body_present","final_post_count",
        "error_context","observed_final_post_count","sdk_worker_exit_code",
        "worker_result_present","progress_present",
             "settings_sent_verified","sent_model","sent_reasoning_effort",
             "observed_model","observed_reasoning_effort","probe_count",
             "readback_status","sdk_worker_pid","sdk_worker_exited","response_waited",
             "rate_wait_seconds","rate_wait_budget_seconds","submit_deadline_seconds","readback_grace_seconds","matching_message_id",
             "matching_message_created_at","verified_chat_url",
             "verification_source","post_http_status","sse_assistant_message_id",
             "sse_done","sse_ack_at","sse_conflict","sse_close_completed",
             "sse_close_at","sse_close_curl_exit","uploaded_files","route_reject_code")
            if k in result}
    if result.get("confirmed") is True and result.get("conversation_id")==m.group(2):
        core.update_intent(intent,task,"DELIVERED",provider="CWA_HTTP_POST_SSE",
                           matching_message_found=True,readback_status="POST_SSE_CONFIRMED_SUBMISSION",
                           exact_target_url=url,matching_message_id=result["message_id"],
                           readback_at=time.time(),readback_actor="CWA_POST_SSE")
        persist("DELIVERED",delivery_verified=True,durable_chat_url_verified=True,
                cleanup_invariant="PERSISTENT_REUSED",
                verification_source="CWA_POST_SSE_ACK",
                message_id=result.get("message_id"),error=None)
    elif result.get("not_submitted_proven") is True:
        reason="RATE_LIMIT_PAUSE" if result.get("error_class")=="RATE_LIMIT_PAUSE" else "PROJECT_CONTINUATION_PREFLIGHT_FAILED"
        if result.get("error_evidence") in ("SDK_PREPARE_FAILURE_BEFORE_FINAL_POST","SDK_RATE_FAILURE_BEFORE_FINAL_POST"):
            reason=result["error_diagnostic"]
        core.update_intent(intent,task,"FAILED_PRE_SUBMIT",reason=reason)
        persist("FAILED_PRE_SUBMIT",not_submitted_proven=True,error=reason)
    else:
        diagnostic=result.get("error_diagnostic")
        reason=diagnostic if diagnostic in ("CONVERSATION_LIMIT_REACHED","REQUEST_TOO_LARGE","HTTP_413_UNKNOWN") else "CWA_STATUS_UNCERTAIN"
        if diagnostic=="CONVERSATION_LIMIT_REACHED":
            try:remember_limit(url,result)
            except Exception as e:record["cwa_observation"]["limit_marker_error_class"]=type(e).__name__
        core.update_intent(intent,task,"DELIVERY_UNKNOWN",reason=reason)
        persist("DELIVERY_UNKNOWN",error=reason)
    return record

def main():
    if sys.argv[1:]==["--sdk-send"]:
        return sdk_worker()
    if sys.argv[1:]==["--check"]:
        print(json.dumps({"package_python":PYTHON.is_file(),"node24":NODE.is_file(),
              "auth_ready":AUTH.is_file() and AUTH.stat().st_size>0,
              "send_chat":"SDK_CONTINUATION",
              "send_project":"SDK_PROJECT_NATIVE_CANDIDATE"}))
        return 0
    raise SystemExit("Use --check or --sdk-send")

if __name__=="__main__":
    raise SystemExit(main())
