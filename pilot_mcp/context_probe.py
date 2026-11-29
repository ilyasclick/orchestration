"""Privacy-minimizing, request-local client metadata diagnostics."""
from hashlib import sha256
import re

_FIELDS = ("openai/subject", "openai/session", "openai/organization",
           "openai/locale", "openai/userAgent", "openai/userLocation")
_IDS = frozenset(_FIELDS[:3])
_LOCALE = re.compile(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8}){0,5}")

def probe(meta, tenant: str) -> dict:
    """Return only allowlisted presence and tenant-scoped identifier fingerprints."""
    data = meta if isinstance(meta, dict) else {}
    fields = {}
    for key in _FIELDS:
        value = data.get(key)
        row = {"present": key in data}
        if key in _IDS and isinstance(value, str) and 0 < len(value) <= 4096:
            row["fingerprint"] = sha256(("maestro-context-v1\0"+tenant+"\0"+key+"\0"+value).encode("utf-8")).hexdigest()
        elif key == "openai/locale" and isinstance(value, str) and len(value) <= 64 and _LOCALE.fullmatch(value):
            row["value"] = value
        fields[key] = row
    return {"status": "OK", "source": "MCP tools/call _meta",
            "metadata_available": bool(data), "fields": fields,
            "authorization_source": "Google OAuth", "client_metadata_trusted": False,
            "persisted": False, "raw_identifiers_returned": False,
            "location_and_user_agent": "presence_only"}
