"""Build from the fixed published Git commit, never from a mutable working tree."""
import hashlib
import json
import subprocess
from pathlib import Path
from pilot_mcp.protocol_registry import SOURCE_COMMIT, SOURCE_TAG, LATEST

ROOT=Path(__file__).resolve().parents[1]
PREFIX="Orchestration/protocol/releases/"
def git(*args):
    return subprocess.check_output(["git","-C",str(ROOT),*args])
def blob(path):
    return git("show",f"{SOURCE_COMMIT}:{path}")
def row(path,file,kind):
    raw=blob(path)
    assert (ROOT/path).read_bytes()==raw, path
    return {"file":file,"kind":kind,"path":path,"bytes":len(raw),"sha256":hashlib.sha256(raw).hexdigest(),
            "git_blob":git("rev-parse",f"{SOURCE_COMMIT}:{path}").decode().strip()}
def build():
    assert git("rev-parse",SOURCE_TAG+"^{commit}").decode().strip()==SOURCE_COMMIT
    paths=git("ls-tree","-r","--name-only",SOURCE_COMMIT,PREFIX).decode().splitlines()
    versions={}
    order=["0.1.0","0.2.0","0.3.0","0.4.0","0.4.1","0.4.2","0.4.3","0.5.0"]
    historical=json.loads(blob(PREFIX+"v0.5.0/MANIFEST.json"))
    for r in historical["historical_files"]+historical["protocol_files"]:
        raw=blob(r["path"])
        assert hashlib.sha256(raw).hexdigest()==r["sha256"] and len(raw)==r["bytes"],r["path"]
    for i,v in enumerate(order):
        stem=PREFIX+"v"+v
        p=stem+".md" if stem+".md" in paths else stem+"/PROTOCOL.md"
        raw=blob(p)
        assert (b"status: STABLE" in raw or (v==LATEST and historical["status"]=="STABLE" and historical["target_version"]==v)),p
        files=[row(p,"PROTOCOL.md","protocol")]
        for item in sorted(x for x in paths if x.startswith(stem+"/") and x!=p):
            rel=item[len(stem)+1:]
            files.append(row(item,rel,"template" if rel=="PROJECT_INSTRUCTIONS_TEMPLATE.md" else "manifest" if rel=="MANIFEST.json" else "section"))
        if v!=LATEST:
            archive="skills/orchestration/references/history/v"+v+".md"
            assert blob(archive).rstrip(b"\r\n")==raw.rstrip(b"\r\n"),v
            if v=="0.4.3":
                assert blob("skills/orchestration/references/history/v0.4.3-PROJECT_INSTRUCTIONS_TEMPLATE.md").rstrip(b"\r\n")==blob(stem+"/PROJECT_INSTRUCTIONS_TEMPLATE.md").rstrip(b"\r\n")
        versions[v]={"inheritance":order[2:i] if 3<=i<=6 else [],"files":files}
    assert set(paths)=={r["path"] for e in versions.values() for r in e["files"]}|{p for p in paths if "-draft" in p}
    return {"source_tag":SOURCE_TAG,"source_commit":SOURCE_COMMIT,"latest":LATEST,"versions":versions}

if __name__=="__main__":
    (ROOT/"pilot_mcp/stable_releases.json").write_text(json.dumps(build(),indent=2)+"\n",encoding="utf-8")
