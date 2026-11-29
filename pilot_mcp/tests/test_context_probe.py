import asyncio
import json
import time
from pilot_mcp.context_probe import probe

def test_allowlist_and_tenant_isolation():
    meta={"openai/subject":"user-fake", "openai/session":"chat-fake",
          "openai/organization":"org-fake", "openai/locale":"ru-RU",
          "openai/userAgent":"private-agent", "openai/userLocation":{"city":"private-city"},
          "authorization":"secret-token", "openai/unknown":"secret-extra"}
    result=probe(meta,"tenant-a")
    raw=json.dumps(result)
    for value in ("user-fake","chat-fake","org-fake","private-agent","private-city","secret-token","secret-extra"):
        assert value not in raw
    assert result["fields"]["openai/locale"]["value"]=="ru-RU"
    assert all(f["present"] for f in result["fields"].values())
    assert result==probe(meta,"tenant-a")
    assert result["fields"]["openai/session"]["fingerprint"]!=probe(meta,"tenant-b")["fields"]["openai/session"]["fingerprint"]
    assert not result["persisted"] and not result["client_metadata_trusted"]

def test_absence_and_malformed():
    for meta in (None, {}, "bad", []):
        assert not any(f["present"] for f in probe(meta,"t")["fields"].values())
    r=probe({"openai/session":{"token":"secret"}, "openai/locale":"invalid locale"}, "t")
    assert r["fields"]["openai/session"]=={"present":True}
    assert r["fields"]["openai/locale"]=={"present":True}

def test_real_mcp_meta(tmp_path, monkeypatch):
    from fastmcp import Client
    from pilot_mcp.store import Principal, PilotError
    monkeypatch.setenv("PILOT_DB",str(tmp_path/"context.sqlite3"))
    monkeypatch.setenv("PILOT_GOOGLE_CLIENT",str(tmp_path/"absent.json"))
    from pilot_mcp import server
    monkeypatch.setattr(server,"identity",lambda:Principal("test","test@example.test",time.time()+60,"test"))
    async def run():
        async with Client(server.mcp) as c:
            assert "context_probe" in {t.name for t in await c.list_tools()}
            r=await c.call_tool("context_probe",{},meta={"openai/session":"synthetic-session","openai/locale":"en-US","authorization":"synthetic-secret"})
            assert r.data["status"]=="OK"
            assert r.data["fields"]["openai/session"]["present"]
            assert r.data["fields"]["openai/locale"]["value"]=="en-US"
            assert "synthetic-session" not in json.dumps(r.data)
            assert "synthetic-secret" not in json.dumps(r.data)
            empty=await c.call_tool("context_probe",{})
            assert not empty.data["fields"]["openai/session"]["present"]
    asyncio.run(run())
