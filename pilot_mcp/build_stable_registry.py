"""Build the exact stable registry from a pinned Git ref and verified runtime files."""
import hashlib
import json
import os
import subprocess
from pathlib import Path
from pilot_mcp.protocol_registry import SOURCE_COMMIT, SOURCE_REF, SOURCE_TAG, LATEST

ROOT = Path(__file__).resolve().parents[1]
SOURCE_REPO = Path(os.environ.get("ORCH_SOURCE_REPO", Path(__file__).resolve().parents[1]))
PREFIX = "Orchestration/protocol/releases/"

def git(*args):
    return subprocess.check_output(["git", "-c", f"safe.directory={SOURCE_REPO}", "-C", str(SOURCE_REPO), *args])

def blob(path):
    return git("show", f"{SOURCE_COMMIT}:{path}")

def row(path, file, kind):
    raw = blob(path)
    assert (ROOT / path).read_bytes() == raw, path
    return {"file":file,"kind":kind,"path":path,"bytes":len(raw),
            "sha256":hashlib.sha256(raw).hexdigest(),
            "git_blob":git("rev-parse",f"{SOURCE_COMMIT}:{path}").decode().strip()}

def build():
    remote_ref = "refs/remotes/origin/" + SOURCE_REF
    assert git("rev-parse",f"{remote_ref}^{{commit}}").decode().strip() == SOURCE_COMMIT
    paths = git("ls-tree","-r","--name-only",SOURCE_COMMIT,PREFIX).decode().splitlines()
    versions = {}
    order = ["0.1.0","0.2.0","0.3.0","0.4.0","0.4.1","0.4.2","0.4.3","0.5.0","0.5.1"]
    historical = json.loads(blob(PREFIX+"v0.5.0/MANIFEST.json"))
    for item in historical["historical_files"] + historical["protocol_files"]:
        raw = blob(item["path"])
        assert hashlib.sha256(raw).hexdigest() == item["sha256"] and len(raw) == item["bytes"], item["path"]

    for i, version in enumerate(order):
        stem = PREFIX + "v" + version
        if version == "0.5.1":
            release_manifest = json.loads(blob(stem + "/MANIFEST.json"))
            assert release_manifest["release_status"] == "STABLE"
            assert release_manifest["release_version"] == version
            assert release_manifest["source_ref"] == SOURCE_REF
            assert release_manifest["protocol_payload_digest_sha256"] == "76b933538e875082f62562f352e0277bbccda10436c37be77be4a4a4dfcd338b"
            files = []
            for item in release_manifest["protocol_files"]:
                path = stem + "/" + item["path"]
                raw = blob(path)
                assert len(raw) == item["bytes"] and hashlib.sha256(raw).hexdigest() == item["sha256"], path
                files.append(row(path, item["path"], item["kind"]))
            files.append(row(stem + "/MANIFEST.json", "MANIFEST.json", "manifest"))
            inheritance = []
        else:
            protocol_path = stem + ".md" if stem + ".md" in paths else stem + "/PROTOCOL.md"
            raw = blob(protocol_path)
            if version == "0.5.0":
                assert historical["status"] == "STABLE" and historical["target_version"] == version
            else:
                assert b"status: STABLE" in raw, protocol_path
            files = [row(protocol_path, "PROTOCOL.md", "protocol")]
            for path in sorted(x for x in paths if x.startswith(stem + "/") and x != protocol_path):
                rel = path[len(stem) + 1:]
                kind = "template" if rel == "PROJECT_INSTRUCTIONS_TEMPLATE.md" else "manifest" if rel == "MANIFEST.json" else "section"
                files.append(row(path, rel, kind))
            if version != LATEST:
                archive = "skills/orchestration/references/history/v" + version + ".md"
                assert blob(archive).rstrip(b"\r\n") == raw.rstrip(b"\r\n"), version
                if version == "0.4.3":
                    archived_template = blob("skills/orchestration/references/history/v0.4.3-PROJECT_INSTRUCTIONS_TEMPLATE.md")
                    assert archived_template.rstrip(b"\r\n") == blob(stem + "/PROJECT_INSTRUCTIONS_TEMPLATE.md").rstrip(b"\r\n")
            inheritance = order[2:i] if 3 <= i <= 6 else []
        versions[version] = {"inheritance":inheritance,"files":files}

    expected = {item["path"] for entry in versions.values() for item in entry["files"]}
    assert set(paths) == expected | {path for path in paths if "-draft" in path}
    return {"source_ref":SOURCE_REF,"source_tag":SOURCE_TAG,"source_commit":SOURCE_COMMIT,
            "latest":LATEST,"versions":versions}

if __name__ == "__main__":
    target = ROOT / "pilot_mcp/stable_releases.json"
    target.write_text(json.dumps(build(), indent=2) + "\n", encoding="utf-8")
