import importlib.util
import json
import socket
import time
from pathlib import Path
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor

import pytest

def load_broker():
    path = Path(__file__).resolve().parents[1] / "deploy" / "maestro-voice-broker.py"
    spec = importlib.util.spec_from_file_location("broker_062_test", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m

@pytest.fixture
def rig(tmp_path, monkeypatch):
    m = load_broker()
    t1, t2 = "t_"+"1"*32, "t_"+"2"*32
    registry = {}
    for t in (t1,t2):
        a = tmp_path/t
        a.write_text("test auth")
        registry[t] = {"auth_file":str(a),"base":str(tmp_path),"uid":1000,"gid":1000}
    monkeypatch.setattr(m,"load_registry",lambda:registry)
    calls = []
    def run(command, **kw):
        req = json.loads(kw["input"])
        assert "_maestro_cache_read" not in req["args"]
        calls.append(req)
        return SimpleNamespace(returncode=0,stdout=json.dumps({"status":"OK","serial":len(calls)}))
    monkeypatch.setattr(m.subprocess,"run",run)
    def call(op="projects", tenant=t1, cached=True, **args):
        return m.invoke({"tenant":tenant,"operation":op,"args":{**args,"_maestro_cache_read":cached},"timeout":3})
    return m,t1,t2,registry,calls,call

def test_cache_tenant_fresh_mutation_and_auth(rig):
    m,t1,t2,registry,calls,call=rig
    assert call()["cache_hit"] is False
    assert call()["cache_hit"] is True
    assert call(tenant=t2)["cache_hit"] is False
    assert call(cached=False)["cache_hit"] is False
    assert call("send")["cache_hit"] is False
    assert call()["cache_hit"] is False
    assert call(tenant=t2)["cache_hit"] is True
    Path(registry[t1]["auth_file"]).write_text("new auth")
    assert call()["cache_hit"] is False
    assert len(calls)==6

def test_concurrent_reads_coalesce(rig):
    m,t1,t2,registry,calls,call=rig
    with ThreadPoolExecutor(max_workers=12) as pool:
        out=list(pool.map(lambda _:call(),range(20)))
    assert len(calls)==1
    assert sum(x["cache_hit"] for x in out)==19

def test_expiry_and_read_response_shared(rig,monkeypatch):
    m,t1,t2,registry,calls,call=rig
    assert not call("read",chat_id="a")["cache_hit"]
    assert call("response",chat_id="a")["cache_hit"]
    assert not call("response",chat_id="b")["cache_hit"]
    monkeypatch.setitem(m.READ_TTL,"read",0)
    assert not call("read",chat_id="a")["cache_hit"]

def test_failed_fresh_does_not_leave_old_snapshot(rig,monkeypatch):
    m,t1,t2,registry,calls,call=rig
    call()
    monkeypatch.setattr(m.subprocess,"run",lambda *a,**k:SimpleNamespace(returncode=1,stdout=""))
    assert call(cached=False)["status"]=="EXECUTION_FAILED"
    assert call()["status"]=="EXECUTION_FAILED"

def test_disconnected_peer_never_starts(rig):
    m,t1,t2,registry,calls,call=rig
    s,c=socket.socketpair()
    c.shutdown(socket.SHUT_WR)
    assert not m.peer_gone(s)
    c.close()
    try:
        assert m.invoke({"tenant":t1,"operation":"projects","args":{},"timeout":1},s)["status"]=="BROKER_CLIENT_DISCONNECTED"
        assert not calls
    finally:
        s.close()

def test_deadline_includes_queue_wait(rig):
    m,t1,t2,registry,calls,call=rig
    lock=m.tenant_lock(t1)
    lock.acquire()
    try:
        start=time.monotonic()
        result=m.invoke({"tenant":t1,"operation":"projects","args":{},"timeout":1})
        assert result["status"]=="BROKER_QUEUE_TIMEOUT"
        assert time.monotonic()-start<1.5
        assert not calls
    finally:
        lock.release()

def test_name_resolution_cache_is_read_only(tmp_path,monkeypatch):
    from pilot_mcp import server
    from pilot_mcp.store import Store
    store=Store(tmp_path/"db.sqlite")
    tenant="test-tenant"
    pid="g-p-"+"a"*32
    store.set_voice(tenant,True)
    store.bind_project(tenant,"Example","/Example/",pid,None,"verified")
    monkeypatch.setattr(server,"store",store)
    calls=[]
    def fake(t,op,args=None,timeout=120):
        calls.append((op,args))
        return {"status":"OK","projects":[{"name":"Example","project_id":pid}]}
    monkeypatch.setattr(server,"voice_http_call",fake)
    assert server._resolve_project_id(tenant,"Example",read_only=True)["status"]=="OK"
    assert calls==[]
    assert server._resolve_project_id(tenant,"Example")["status"]=="OK"
    assert calls[-1]==("projects",{})

def test_scoped_chat_write_invalidation(rig):
    m,t1,t2,registry,calls,call=rig
    p1,p2="g-p-"+"a"*32,"g-p-"+"b"*32
    c1,c2="12345678-1234-1234-1234-123456789abc","22345678-1234-1234-1234-123456789abc"
    for op,args in [
        ("projects",{}),("chats",{}),("chats",{"project_id":p1}),
        ("chats",{"project_id":p2}),("read",{"project_id":p1,"chat_id":c1}),
        ("read",{"project_id":p1,"chat_id":c2}),("read",{"project_id":None,"chat_id":c1})
    ]:
        assert not call(op,**args)["cache_hit"]
    assert not call("chats",tenant=t2,project_id=p1)["cache_hit"]
    call("archive",project_id=p1,chat_id=c1)
    assert call()["cache_hit"]
    assert not call("chats")["cache_hit"]
    assert not call("chats",project_id=p1)["cache_hit"]
    assert call("chats",project_id=p2)["cache_hit"]
    assert not call("read",project_id=p1,chat_id=c1)["cache_hit"]
    assert call("read",project_id=p1,chat_id=c2)["cache_hit"]
    assert not call("read",project_id=None,chat_id=c1)["cache_hit"]
    assert call("chats",tenant=t2,project_id=p1)["cache_hit"]

def test_create_chat_invalidates_lists_not_pins_or_other_projects(rig):
    m,t1,t2,registry,calls,call=rig
    p1,p2="g-p-"+"a"*32,"g-p-"+"b"*32
    call(); call("chats",project_id=p1); call("chats",project_id=p2); call("chats")
    call("send",url=f"https://chatgpt.com/g/{p1}/project",action="send_project")
    assert call()["cache_hit"]
    assert not call("chats",project_id=p1)["cache_hit"]
    assert call("chats",project_id=p2)["cache_hit"]
    assert not call("chats")["cache_hit"]
    call("project_create",name="test")
    assert not call()["cache_hit"]
    assert not call("chats",project_id=p2)["cache_hit"]

def test_uncertain_write_still_invalidates_only_affected_scope(rig,monkeypatch):
    m,t1,t2,registry,calls,call=rig
    p1,p2="g-p-"+"a"*32,"g-p-"+"b"*32
    cid="12345678-1234-1234-1234-123456789abc"
    call("chats",project_id=p1); call("chats",project_id=p2)
    original=m.subprocess.run
    def uncertain(cmd,**kw):
        if json.loads(kw["input"])["operation"]=="rename":
            raise m.subprocess.TimeoutExpired(cmd,1)
        return original(cmd,**kw)
    monkeypatch.setattr(m.subprocess,"run",uncertain)
    assert call("rename",project_id=p1,chat_id=cid)["status"]=="EXECUTION_TIMEOUT"
    assert not call("chats",project_id=p1)["cache_hit"]
    assert call("chats",project_id=p2)["cache_hit"]

def test_default_read_cache_and_explicit_fresh(tmp_path,monkeypatch):
    from pilot_mcp import server
    from pilot_mcp.store import Store,Principal
    store=Store(tmp_path/"db.sqlite")
    owner=Principal("test-sub","test@example.test",time.time()+60,"test")
    store.set_voice(owner.tenant,True)
    monkeypatch.setattr(server,"store",store)
    monkeypatch.setattr(server,"identity",lambda:owner)
    calls=[]
    def fake(t,op,args=None,timeout=120):
        calls.append((op,args))
        return {"status":"OK"}
    monkeypatch.setattr(server,"voice_http_call",fake)
    pid="g-p-"+"a"*32
    cid="12345678-1234-1234-1234-123456789abc"
    for fn,args in [(server.voice_projects,{}),(server.voice_chats,{"project_id":pid}),(server.voice_project_chats,{"project_id":pid}),(server.voice_read,{"project_id":pid,"chat_id":cid}),(server.voice_response,{"project_id":pid,"chat_id":cid})]:
        assert fn(**args)["status"]=="OK"
        assert calls[-1][1]["_maestro_cache_read"] is True
        assert fn(**args,fresh=True)["status"]=="OK"
        assert "_maestro_cache_read" not in calls[-1][1]

def test_tenant_queue_backpressure_is_atomic_and_idempotent(tmp_path,monkeypatch):
    from pilot_mcp import live_queue
    from pilot_mcp.store import Store
    store=Store(tmp_path/"queue.sqlite")
    q=live_queue.LiveQueue(store)
    monkeypatch.setattr(live_queue,"MAX_PENDING_PER_TENANT",3)
    def submit(i,tenant="a"):
        return q.submit(tenant,"archive","target",{"task_id":f"task_{i:04d}"},"owner")
    with ThreadPoolExecutor(max_workers=8) as pool:
        out=list(pool.map(submit,range(12)))
    assert sum(x["status"]=="QUEUED_DURABLE" for x in out)==3
    assert sum(x["status"]=="QUEUE_BACKPRESSURE" for x in out)==9
    assert len(q.list_tasks("a"))==3
    existing=next(i for i,x in enumerate(out) if x["status"]=="QUEUED_DURABLE")
    assert submit(existing)["status"]=="ALREADY_QUEUED_OR_TERMINAL"
    assert submit(100,"b")["status"]=="QUEUED_DURABLE"
    with store.db() as c:
        c.execute("UPDATE voice_tasks SET state='DONE' WHERE tenant='a' AND task_id=?",(f"task_{existing:04d}",))
        c.commit()
    assert submit(101)["status"]=="QUEUED_DURABLE"
