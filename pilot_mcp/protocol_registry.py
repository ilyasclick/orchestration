"""Exact, immutable public releases; no Library or tenant-state access."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = Path(__file__).with_name("stable_releases.json")
LATEST = "0.5.0"
SOURCE_TAG = "v0.3.0"
SOURCE_COMMIT = "468d677b5bd9584f451544b517778732eb51e671"

def manifest():
    data = json.loads(REGISTRY.read_text(encoding="utf-8"))
    if data["source_commit"] != SOURCE_COMMIT or data["latest"] != LATEST:
        raise ValueError("release registry provenance mismatch")
    return data

def _entry(version):
    return manifest()["versions"].get(version) if isinstance(version, str) else None

def _read(row):
    raw = (ROOT / row["path"]).read_bytes()
    if len(raw) != row["bytes"] or hashlib.sha256(raw).hexdigest() != row["sha256"]:
        raise ValueError("release digest mismatch: " + row["path"])
    return raw.decode("utf-8")

def _failure(version, exc):
    return {"status":"PROTOCOL_UNAVAILABLE","version":version,"message":str(exc),
            "block_mutations":True,"fallback":None}

def _unknown(version):
    return _failure(version, "Exact published STABLE is not registered; no fallback.")

def _chain(version, versions):
    chain = versions[version]["inheritance"] + [version]
    return [{"version":v, "files":versions[v]["files"]} for v in chain]

def releases():
    try:
        data = manifest()
        return {"status":"OK","latest_published_stable":LATEST,"source_tag":SOURCE_TAG,
                "source_commit":SOURCE_COMMIT,
                "versions":[{"version":v,"status":"STABLE","inheritance":e["inheritance"]}
                            for v,e in data["versions"].items()],
                "local_pin_changed":False}
    except (OSError,ValueError,KeyError) as exc:
        return _failure(None,exc)

def describe(version):
    try:
        data=manifest()
        if version not in data["versions"]:
            return _unknown(version)
        chain=_chain(version,data["versions"])
        for entry in chain:
            for row in entry["files"]:
                _read(row)
        return {"status":"OK","version":version,"release_status":"STABLE","source_tag":SOURCE_TAG,
                "source_commit":SOURCE_COMMIT,"read_order":chain,
                "local_pin_changed":False,"template":next((r["file"] for r in chain[-1]["files"] if r["kind"]=="template"),None),
                "precedence":"Read oldest to newest; later delta overrides only conflicts. 0.5.0 is self-contained.",
                "source":"maestro_published_release"}
    except (OSError,ValueError,KeyError,TypeError) as exc:
        return _failure(version,exc)

def read_file(version, file):
    result=describe(version)
    if result["status"]!="OK":
        return result
    # Only exact logical IDs from the pinned release are accepted.
    entry=result["read_order"][-1]
    row=next((r for r in entry["files"] if r["file"]==file),None)
    if row is None:
        return {"status":"NOT_FOUND","version":version,"available":[r["file"] for r in entry["files"]]}
    try:
        return {"status":"OK","version":version,"protocol":version,"release_status":"STABLE",
                "source_tag":SOURCE_TAG,"source_commit":SOURCE_COMMIT,**row,"content":_read(row)}
    except (OSError,ValueError,KeyError) as exc:
        return _failure(version,exc)

def full(version):
    result=describe(version)
    if result["status"]!="OK":
        return result
    try:
        return {**result,"documents":[{"version":entry["version"],**row,"content":_read(row)}
            for entry in result["read_order"] for row in entry["files"]]}
    except (OSError,ValueError,KeyError) as exc:
        return _failure(version,exc)

def healthy():
    data=releases()
    return data["status"]=="OK" and all(describe(v["version"])["status"]=="OK" for v in data["versions"])
