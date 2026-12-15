#!/usr/bin/env python3
"""Immutable per-send model and reasoning settings for OrchVoice CWA."""
from __future__ import annotations
import re
import orchvoice_core as core

DEFAULT_MODEL="gpt-6"
DEFAULT_REASONING_EFFORT="high"
EFFORTS={"instant","medium","high"}
MODEL_PATTERN=re.compile(r"^[a-z][a-z0-9._-]{2,79}$")
INSTANT_MODELS=frozenset({"gpt-6-instant","gpt-5-3-mini"})

def resolve_profile(op):
    if not isinstance(op,dict):
        raise ValueError("INVALID_SEND_OPERATION")
    raw_model=op.get("model")
    raw_effort=op.get("reasoning_effort")
    if raw_model is not None and (not isinstance(raw_model,str) or not MODEL_PATTERN.fullmatch(raw_model)):
        raise ValueError("INVALID_MODEL_SLUG")
    if raw_effort is not None:
        if not isinstance(raw_effort,str) or not raw_effort.strip():
            raise ValueError("INVALID_REASONING_EFFORT")
        raw_effort=raw_effort.strip().lower()
        raw_effort={"extended":"high","standard":"medium","off":"instant","none":"instant"}.get(raw_effort,raw_effort)
        if raw_effort not in EFFORTS:
            raise ValueError("UNSUPPORTED_REASONING_EFFORT")
    model=raw_model or ("gpt-6-instant" if raw_effort=="instant" else DEFAULT_MODEL)
    effort=raw_effort or ("instant" if model in INSTANT_MODELS else DEFAULT_REASONING_EFFORT)
    if model in INSTANT_MODELS and effort!="instant":
        raise ValueError("INSTANT_MODEL_CANNOT_USE_REASONING")
    if model=="gpt-6" and effort=="instant":
        raise ValueError("USE_GPT6_INSTANT_MODEL_FOR_INSTANT")
    return {"model":model,"reasoning_effort":effort}

def sent_effort(effort):
    if effort=="high":return "extended"
    if effort=="medium":return "standard"
    if effort=="instant":return None
    raise ValueError("UNSUPPORTED_EFFORT")

def send_identity(op):
    """Include immutable settings in the intent, unlike legacy text-only IDs."""
    profile=resolve_profile(op)
    legacy_intent,legacy_digest=core.operation_identity(op["action"],op["url"],op["instruction"])
    payload={"schema":"orchvoice-cwa-profile-intent-v1",
             "legacy_digest":legacy_digest,**profile}
    attachments=op.get("attachments") or []
    if attachments:
        normalized=[]
        if not isinstance(attachments,list) or len(attachments)>5:
            raise ValueError("INVALID_ATTACHMENT_INTENT")
        for item in attachments:
            if not isinstance(item,dict):
                raise ValueError("INVALID_ATTACHMENT_INTENT")
            name=item.get("file_name")
            size=item.get("size_bytes")
            digest_value=item.get("sha256")
            if (not isinstance(name,str) or not name or len(name.encode("utf-8"))>180
                    or "/" in name or "\\" in name
                    or type(size) is not int or size<1 or size>100*1024*1024
                    or not isinstance(digest_value,str) or not re.fullmatch(r"[0-9a-f]{64}",digest_value)):
                raise ValueError("INVALID_ATTACHMENT_INTENT")
            normalized.append({"file_name":name,"size_bytes":size,"sha256":digest_value})
        payload["attachments"]=normalized
    digest=core.sha256_bytes(core.canonical_json(payload))
    return "i_"+digest[:48],digest

def send_kwargs(op):
    return resolve_profile(op)

def models():
    return {"status":"OK","default_model":DEFAULT_MODEL,
            "default_reasoning_effort":DEFAULT_REASONING_EFFORT,
            "presets":[
                {"model":"gpt-6","reasoning_effort":"high","profile":"HIGH"},
                {"model":"gpt-6","reasoning_effort":"medium","profile":"MEDIUM"},
                {"model":"gpt-6-instant","reasoning_effort":"instant","profile":"INSTANT"}],
            "custom_model_slugs":True,
            "note":"Custom model availability and entitlement are server-dependent."}
