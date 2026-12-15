"""Verify routes are honest and do not mutate the Library or SQLite."""
from pilot_mcp.client_library import INTENTS, client_plan, catalog

def test_all_protocol_commands_have_routes():
    assert len(INTENTS)==14
    assert len(catalog())==15
    for intent in INTENTS:
        p=client_plan(intent,"/Example","branch-1","0.4.3")
        assert p["status"]=="CLIENT_ACTION_REQUIRED"
        assert p["storage"]=="chatgpt_library"
        assert p["executed"] is False and p["readback_confirmed"] is False
        assert p["client_steps"]

def test_readonly_and_mutation_boundaries():
    for intent in ["BRANCH_LIST","BRANCH_RESUME","BRANCH_CLOSURE_CRITERIA","VERSION_CHECK","INDEPENDENT_AUDIT","STATUS_READ","HELP"]:
        assert client_plan(intent)["effect"]=="read_only"
    assert client_plan("BRANCH_ARCHIVE")["effect"]=="mutating"
    assert client_plan("PROJECT_UPGRADE")["effect"]=="mutating"

def test_invalid_targets():
    assert client_plan("BRANCH_LIST","../other")["status"]=="INVALID_PROJECT_ROOT"
    assert client_plan("BRANCH_LIST","/Example/../other")["status"]=="INVALID_PROJECT_ROOT"
    assert client_plan("BRANCH_RESUME","/Example","../other")["status"]=="INVALID_BRANCH_ID"
    assert client_plan("NOPE")["status"]=="INVALID_INTENT"


def test_mcp_catalog_and_real_routing_contract(tmp_path,monkeypatch):
    import asyncio
    import time
    from fastmcp import Client
    monkeypatch.setenv("PILOT_DB",str(tmp_path/"initial.sqlite3"))
    monkeypatch.setenv("PILOT_GOOGLE_CLIENT",str(tmp_path/"absent.json"))
    from pilot_mcp import server
    from pilot_mcp.store import Principal,Store
    principal=Principal('synthetic-maestro-test','test@example.test',time.time()+60,'test')
    monkeypatch.setattr(server,'identity',lambda:principal)
    monkeypatch.setattr(server,'store',Store(tmp_path/'isolated.sqlite3'))
    async def check():
        async with Client(server.mcp) as c:
            tools={t.name for t in await c.list_tools()}
            assert all(row['tool'] in tools for row in catalog())
            for name,args,status in [('project_list',{},'CLIENT_ACTION_REQUIRED'),('branch_list',{},'PROJECT_NAME_REQUIRED'),('branch_list',{'project_id':'/Example'},'CLIENT_ACTION_REQUIRED'),('branch_archive',{'project_id':'/Example','branch_id':'sample','approval_ref':'test'},'CLIENT_ACTION_REQUIRED')]:
                r=await c.call_tool(name,args)
                assert r.data['status']==status
                assert r.data['executed'] is False
            p=await c.call_tool('project_list',{'storage':'server'})
            assert p.data['projects']==[]
            assert server.store.list_projects(principal.tenant)==[]
    asyncio.run(check())
