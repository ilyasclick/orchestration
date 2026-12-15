import asyncio
import hashlib
from pathlib import Path
from pilot_mcp import protocol_registry as r
from pilot_mcp.client_library import client_plan, catalog
from pilot_mcp.conversion import conversion_plan

def test_all_exact_stable():
    expected=["0.1.0","0.2.0","0.3.0","0.4.0","0.4.1","0.4.2","0.4.3","0.5.0","0.5.1"]
    assert [e["version"] for e in r.releases()["versions"]]==expected
    assert r.healthy()
    for v in expected:
        release=r.full(v)
        assert release["version"]==v and release["release_status"]=="STABLE"
        for doc in release["documents"]:
            assert hashlib.sha256(doc["content"].encode()).hexdigest()==doc["sha256"]
    assert [e["version"] for e in r.describe("0.4.3")["read_order"]]==expected[2:7]
    assert [e["version"] for e in r.describe("0.5.0")["read_order"]]==["0.5.0"]
    assert r.describe("0.4.3")["template"]=="PROJECT_INSTRUCTIONS_TEMPLATE.md"
    assert len([d for d in r.full("0.5.0")["documents"] if d["kind"]=="section"])==10

def test_fail_closed():
    for version in ("0.4.4","0.5.0-rc.1","latest","","v0.4.3","../../etc/passwd"):
        assert r.describe(version)["status"]=="PROTOCOL_UNAVAILABLE"
        assert r.full(version)["fallback"] is None
        assert client_plan("BRANCH_ARCHIVE","/Test","b",version)["block_mutations"]
        assert conversion_plan("/Test",version)["status"] in ("PROTOCOL_UNAVAILABLE","LOCAL_PROTOCOL_UNRESOLVED")
    assert r.read_file("0.4.3","../../etc/passwd")["status"]=="NOT_FOUND"
    assert conversion_plan("/Orchestration/","0.4.3")["status"]=="DEVELOPMENT_PROJECT_EXCLUDED"

def test_corrupt_inheritance_blocks(tmp_path,monkeypatch):
    import shutil
    target=tmp_path/"source"
    shutil.copytree(r.ROOT/"Orchestration/protocol/releases",target/"Orchestration/protocol/releases")
    monkeypatch.setattr(r,"ROOT",target)
    (target/"Orchestration/protocol/releases/v0.3.0.md").write_text("corrupted")
    assert r.describe("0.4.3")["status"]=="PROTOCOL_UNAVAILABLE"
    assert conversion_plan("/Test","0.4.3")["block_mutations"]
    assert conversion_plan("/Test","0.4.3",True)["status"]=="CLIENT_ACTION_REQUIRED"
    assert r.describe("0.5.0")["status"]=="OK"

def test_isolated_conversion_and_rollback(tmp_path):
    project=tmp_path/"Library/Test"
    (project/"Protocol/adopted/v0.3.0").mkdir(parents=True)
    (project/"Protocol/adopted/v0.3.0/ADOPTED.md").write_text("0.3.0 STABLE")
    (project/"branches/b/history").mkdir(parents=True)
    (project/"branches/b/history/data.txt").write_text("unchanged")
    (project/"Status").mkdir()
    (project/"INIT.md").write_text("Test fixture")
    assert not (project.parent/"Orchestration").exists()
    def snapshot():
        return {str(p.relative_to(project)):(p.stat().st_mode,hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None) for p in project.rglob("*")}
    before=snapshot()
    # Settings are simulated separately, not a real ChatGPT settings interface.
    settings=tmp_path/"settings.txt"
    original="old instructions: /Orchestration/protocol/"
    settings.write_text(original)
    p=conversion_plan("/Test/","0.3.0")
    assert p["status"]=="CLIENT_ACTION_REQUIRED" and not p["executed"] and not p["settings_changed"]
    assert "/Orchestration/" not in p["project_instructions"] and "0.3.0" not in p["project_instructions"]
    assert p["adopted_version"]=="0.3.0" and not p["pin_changed"]
    settings.write_text(p["project_instructions"])
    assert r.full("0.3.0")["status"]=="OK"
    assert client_plan("BRANCH_LIST","/Test",adopted_version="0.3.0")["status"]=="CLIENT_ACTION_REQUIRED"
    assert snapshot()==before
    rb=conversion_plan("/Test","0.3.0",True)
    assert rb["intent"]=="PROJECT_CONVERT_ROLLBACK" and not rb["executed"]
    settings.write_text(original)
    assert settings.read_text()==original and snapshot()==before

def test_mcp_tools(tmp_path,monkeypatch):
    import time
    from fastmcp import Client
    monkeypatch.setenv("PILOT_DB",str(tmp_path/"isolated.sqlite3"))
    monkeypatch.setenv("PILOT_GOOGLE_CLIENT",str(tmp_path/"absent.json"))
    from pilot_mcp import server
    from pilot_mcp.store import Principal,Store
    monkeypatch.setattr(server,"store",Store(tmp_path/"isolated.sqlite3"))
    monkeypatch.setattr(server,"identity",lambda:Principal("test","test@example.test",time.time()+60,"test"))
    async def check():
        async with Client(server.mcp) as c:
            names={t.name for t in await c.list_tools()}
            assert {"orchestration_protocol_list","orchestration_protocol_get","orchestration_protocol_file","orchestration_protocol_full","project_convert_to_maestro","project_convert_rollback"}<=names
            for name,args,status in [
                ("orchestration_protocol_list",{},"OK"),
                ("orchestration_protocol_get",{"version":"0.4.3"},"OK"),
                ("orchestration_protocol_file",{"version":"0.3.0","file":"PROTOCOL.md"},"OK"),
                ("orchestration_protocol_full",{"version":"0.4.3"},"OK"),
                ("orchestration_protocol_section",{"section":"0.4.3/PROTOCOL.md"},"OK"),
                ("orchestration_protocol_section",{"section":"01-foundation.md"},"OK"),
                ("orchestration_protocol_section",{"section":"0.4.4/PROTOCOL.md"},"PROTOCOL_UNAVAILABLE"),
                ("project_convert_to_maestro",{"project_root":"/Test","adopted_version":"0.3.0"},"DEPRECATED"),
                ("project_convert_rollback",{"project_root":"/Test","adopted_version":"0.3.0"},"DEPRECATED"),
                ("orchestration_dispatch",{"intent":"BRANCH_ARCHIVE","project_root":"/Test","branch_id":"b","adopted_version":"0.4.4"},"PROTOCOL_UNAVAILABLE"),
                ("orchestration_dispatch",{"intent":"PROJECT_CONVERT_TO_MAESTRO","project_root":"/Test","adopted_version":"0.3.0"},"INVALID_INTENT")]:
                result=await c.call_tool(name,args)
                assert result.data["status"]==status,(name,result.data)
    asyncio.run(check())
