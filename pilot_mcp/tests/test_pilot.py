"""Isolated acceptance tests. Synthetic principals and mock effects only."""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import time

import pytest

from pilot_mcp.queue import Queue
from pilot_mcp.store import PilotError, Principal, Store, authorize

POLICY={"google_client_id":"test-google-client","allowed_emails":["one@example.test","two@example.test"],
        "revoked_emails":[],"revoked_subjects":[]}

def principal(subject,email,expiry=3600):
    return Principal(subject,email,time.time()+expiry,"test-google-client")

@pytest.fixture
def env(tmp_path):
    s=Store(tmp_path/"state.sqlite3")
    p1=authorize(principal("google-sub-one","one@example.test"),POLICY)
    p2=authorize(principal("google-sub-two","two@example.test"),POLICY)
    return s,p1,p2

def expect(code,fn):
    with pytest.raises(PilotError) as e:
        fn()
    assert e.value.code==code

def test_identity_expiry_revoke_audience_and_allowlist():
    expect("AUTH_REQUIRED",lambda:authorize(None,POLICY))
    expect("AUTH_EXPIRED",lambda:authorize(principal("x","one@example.test",-1),POLICY))
    expect("ACCESS_DENIED",lambda:authorize(Principal("x","one@example.test",time.time()+60,"wrong"),POLICY))
    expect("ACCESS_DENIED",lambda:authorize(principal("x","unknown@example.test"),POLICY))
    expect("ACCESS_DENIED",lambda:authorize(Principal("x","one@example.test",time.time()+60,"test-google-client",False),POLICY))
    revoked={**POLICY,"revoked_subjects":["google-sub-one"]}
    expect("ACCESS_REVOKED",lambda:authorize(principal("google-sub-one","one@example.test"),revoked))
    assert authorize(principal("google-sub-two","two@example.test"),POLICY).tenant != authorize(principal("google-sub-one","one@example.test"),POLICY).tenant

def test_projects_and_branches_cross_tenant_spoof(env):
    s,a,b=env
    pa=s.create_project(a.tenant,"alpha","private one")["project_id"]
    pb=s.create_project(b.tenant,"alpha","private two")["project_id"]
    assert pa!=pb
    assert len(s.list_projects(a.tenant))==1
    assert len(s.list_projects(b.tenant))==1
    expect("NOT_FOUND",lambda:s.create_branch(b.tenant,pa,"secret-branch","steal"))
    expect("NOT_FOUND",lambda:s.project_status(b.tenant,pa))
    expect("NOT_FOUND",lambda:s.archive_branch(b.tenant,pa,"secret-branch","owner"))
    s.create_branch(a.tenant,pa,"work-01","Private work")
    s.handoff(a.tenant,pa,"work-01","done","next")
    assert len(s.project_status(a.tenant,pa)["events"])==3
    assert len(s.project_status(b.tenant,pb)["events"])==1
    expect("APPROVAL_REQUIRED",lambda:s.archive_branch(a.tenant,pa,"work-01",""))
    assert s.archive_branch(a.tenant,pa,"work-01","explicit owner approval")["status"]=="ARCHIVED"

def test_voice_default_off_and_tenant_settings(env):
    s,a,b=env
    assert not s.voice_enabled(a.tenant)
    assert not s.voice_enabled(b.tenant)
    s.set_voice(a.tenant,True)
    assert s.voice_enabled(a.tenant)
    assert not s.voice_enabled(b.tenant)
    assert s.set_voice(a.tenant,False)["chat_authorized"] is False

def test_queue_dedup_and_tenant_isolation(env):
    s,a,b=env
    q=Queue(s,pace_seconds=0)
    for tenant in (a.tenant,b.tenant):
        assert q.enqueue_mock(tenant,"task-1","send_chat","mock://target",{"text":"hello"},"approved")["status"]=="QUEUED_DURABLE"
    assert len(q.list_tasks(a.tenant))==1
    assert len(q.list_tasks(b.tenant))==1
    assert q.enqueue_mock(a.tenant,"task-1","send_chat","mock://target",{"text":"hello"},"approved")["status"]=="ALREADY_QUEUED_OR_TERMINAL"
    expect("TASK_ID_CONFLICT",lambda:q.enqueue_mock(a.tenant,"task-1","send_chat","mock://target",{"text":"other"},"approved"))
    expect("DUPLICATE_INTENT",lambda:q.enqueue_mock(a.tenant,"task-2","send_chat","mock://target",{"text":"hello"},"approved"))
    expect("TASK_UNAVAILABLE",lambda:q.stage(b.tenant,"wrong",["does-not-exist"]))
    assert q.stage(a.tenant,"group-1",["task-1"])["status"]=="STAGED"
    expect("TASK_UNAVAILABLE",lambda:q.stage(a.tenant,"group-2",["task-1"]))
    assert q.stage(b.tenant,"group-1",["task-1"])["status"]=="STAGED"
    assert q.group_status(a.tenant,"group-1")["group"]["state"]=="STAGED"

def arm(s,tenant,group):
    with s.db() as c:
        c.execute("UPDATE voice_groups SET state='START_ARMED' WHERE tenant=? AND group_id=?",(tenant,group))

def test_mock_sequential_success_and_no_replay(env,monkeypatch):
    s,a,b=env
    monkeypatch.setenv("PILOT_MOCK_MODE","1")
    q=Queue(s,pace_seconds=0)
    for i in range(3):
        q.enqueue_mock(a.tenant,f"a-{i}","send_chat",f"mock://a/{i}",{"text":str(i)},"approved")
    q.stage(a.tenant,"success-group",["a-0","a-1","a-2"])
    arm(s,a.tenant,"success-group")
    q.run_group_mock(a.tenant,"success-group")
    status=q.group_status(a.tenant,"success-group")
    assert status["group"]["state"]=="COMPLETED"
    assert all(t["state"]=="DONE" and t["attempt_count"]==1 for t in status["tasks"])
    with s.db() as c:
        assert c.execute("SELECT COUNT(*) FROM mock_effects WHERE tenant=?",(a.tenant,)).fetchone()[0]==3
        assert c.execute("SELECT COUNT(*) FROM voice_receipts WHERE tenant=? AND phase='MOCK_READBACK'",(a.tenant,)).fetchone()[0]==3
    expect("GROUP_UNAVAILABLE",lambda:q.run_group_mock(a.tenant,"success-group"))

def test_unknown_stops_remaining_and_recovery_no_retry(env,monkeypatch):
    s,a,b=env
    monkeypatch.setenv("PILOT_MOCK_MODE","1")
    q=Queue(s,pace_seconds=0)
    q.enqueue_mock(a.tenant,"unknown","send_chat","mock://unknown",{"_mock_result":"unknown"},"approved")
    q.enqueue_mock(a.tenant,"later","send_chat","mock://later",{"text":"never"},"approved")
    q.stage(a.tenant,"unknown-group",["unknown","later"])
    arm(s,a.tenant,"unknown-group")
    q.run_group_mock(a.tenant,"unknown-group")
    state=q.group_status(a.tenant,"unknown-group")
    assert state["group"]["state"]=="STOPPED_NEEDS_REVIEW"
    assert [x["state"] for x in state["tasks"]]==["NEEDS_RECONCILIATION","QUEUED"]
    with s.db() as c:
        assert c.execute("SELECT COUNT(*) FROM mock_effects WHERE tenant=?",(a.tenant,)).fetchone()[0]==1
    expect("GROUP_UNAVAILABLE",lambda:q.run_group_mock(a.tenant,"unknown-group"))
    assert q.recover_unverified(a.tenant,"unknown-group")["status"]=="STOPPED_NEEDS_REVIEW"

def test_429_cooldown_shared_across_tenants(env,monkeypatch):
    s,a,b=env
    monkeypatch.setenv("PILOT_MOCK_MODE","1")
    q=Queue(s,pace_seconds=0,cooldown_seconds=3)
    q.enqueue_mock(a.tenant,"rate","send_chat","mock://rate",{"_mock_result":"rate_limit"},"approved")
    q.stage(a.tenant,"rate-group",["rate"])
    arm(s,a.tenant,"rate-group")
    q.run_group_mock(a.tenant,"rate-group")
    assert q.group_status(a.tenant,"rate-group")["tasks"][0]["state"]=="FAILED_NO_SIDE_EFFECT"
    q.enqueue_mock(b.tenant,"other","send_chat","mock://other",{"text":"other"},"approved")
    q.stage(b.tenant,"other-group",["other"])
    arm(s,b.tenant,"other-group")
    q.run_group_mock(b.tenant,"other-group")
    assert q.group_status(b.tenant,"other-group")["tasks"][0]["state"]=="FAILED_NO_SIDE_EFFECT"
    with s.db() as c:
        assert c.execute("SELECT COUNT(*) FROM mock_effects").fetchone()[0]==0

def test_detached_acceptance_and_manifest(env,monkeypatch):
    s,a,b=env
    monkeypatch.setenv("PILOT_MOCK_MODE","1")
    q=Queue(s,pace_seconds=0.01)
    q.enqueue_mock(a.tenant,"async-1","archive","mock://archive",{"x":1},"approved")
    stage=q.stage(a.tenant,"async-group",["async-1"])
    started=time.monotonic()
    result=q.launch_mock_detached(a.tenant,"async-group")
    assert time.monotonic()-started < 1.0
    assert result["status"]=="DISPATCH_ACCEPTED" and not result["delivered"]
    assert result["manifest_sha256"]==stage["manifest_sha256"]
    expect("GROUP_UNAVAILABLE",lambda:q.launch_mock_detached(a.tenant,"async-group"))
    for _ in range(100):
        state=q.group_status(a.tenant,"async-group")
        if state["group"]["state"]=="COMPLETED":
            break
        time.sleep(0.05)
    assert state["group"]["state"]=="COMPLETED"

def test_public_mcp_no_private_identity(tmp_path,monkeypatch):
    monkeypatch.setenv("PILOT_DB",str(tmp_path/"mcp.sqlite3"))
    monkeypatch.setenv("PILOT_ALLOWLIST",str(tmp_path/"missing.json"))
    from fastmcp import Client
    from pilot_mcp import server
    from pilot_mcp.store import Store
    monkeypatch.setattr(server, "store", Store(tmp_path/"mcp.sqlite3"))
    async def check():
        async with Client(server.mcp) as client:
            v=await client.call_tool("orchestration_version",{})
            assert v.data["source_tag"] is None and v.data["source_ref"]=="release/orchestration-protocol-0.5.1"
            p=await client.call_tool("project_list",{})
            assert p.data["status"]=="AUTH_REQUIRED"
            health=await client.call_tool("orchestration_health",{})
            assert health.data["status"]=="HEALTHY"
            h=await client.call_tool("orchestration_help",{})
            assert len(h.data["intents"])==15
    asyncio.run(check())

def test_two_detached_groups_isolated_and_serial(env,monkeypatch):
    s,a,b=env
    monkeypatch.setenv("PILOT_MOCK_MODE","1")
    q=Queue(s,pace_seconds=0.04)
    for tenant,task in ((a.tenant,"alpha"),(b.tenant,"beta")):
        q.enqueue_mock(tenant,task,"archive",f"mock://{task}",{"x":task},"approved")
        q.stage(tenant,f"group-{task}",[task])
    assert q.launch_mock_detached(a.tenant,"group-alpha")["status"]=="DISPATCH_ACCEPTED"
    assert q.launch_mock_detached(b.tenant,"group-beta")["status"]=="DISPATCH_ACCEPTED"
    for _ in range(100):
        sa=q.group_status(a.tenant,"group-alpha")["group"]["state"]
        sb=q.group_status(b.tenant,"group-beta")["group"]["state"]
        if sa==sb=="COMPLETED":break
        time.sleep(0.05)
    assert sa==sb=="COMPLETED"
    with s.db() as c:
        effects=c.execute("SELECT tenant,task_id FROM mock_effects ORDER BY created").fetchall()
        assert len(effects)==2 and len({r["tenant"] for r in effects})==2


def test_armed_group_unverified_does_not_retry(env,monkeypatch):
    s,a,b=env
    monkeypatch.setenv("PILOT_MOCK_MODE","1")
    q=Queue(s,pace_seconds=0)
    q.enqueue_mock(a.tenant,"armed","send_chat","mock://armed",{"text":"x"},"approved")
    q.stage(a.tenant,"armed-group",["armed"])
    arm(s,a.tenant,"armed-group")
    assert q.recover_unverified(a.tenant,"armed-group")["status"]=="STOPPED_NEEDS_REVIEW"
    expect("GROUP_UNAVAILABLE",lambda:q.run_group_mock(a.tenant,"armed-group"))
    with s.db() as c:
        assert c.execute("SELECT COUNT(*) FROM mock_effects").fetchone()[0]==0

def test_project_tasks_are_durable_tenant_scoped_and_not_chat_delivered(env):
    s,a,b=env
    project=s.create_project(a.tenant,"task-project","scope")["project_id"]
    s.create_branch(a.tenant,project,"work-01","Task work")
    task=s.task_add(a.tenant,project,"work-01","task-01","Prepare immutable handoff")
    assert task["status"]=="RECORDED_NOT_DELIVERED"
    assert s.task_add(a.tenant,project,"work-01","task-01","Prepare immutable handoff")["status"]=="ALREADY_RECORDED"
    expect("TASK_ID_CONFLICT",lambda:s.task_add(a.tenant,project,"work-01","task-01","Different instruction"))
    expect("DUPLICATE_INTENT",lambda:s.task_add(a.tenant,project,"work-01","task-02","Prepare immutable handoff"))
    expect("NOT_FOUND",lambda:s.task_list(b.tenant,project))
    expect("NOT_FOUND",lambda:s.task_complete(b.tenant,project,"task-01","fake","next"))
    expect("EVIDENCE_REQUIRED",lambda:s.task_complete(a.tenant,project,"task-01","","next"))
    assert s.task_complete(a.tenant,project,"task-01","Receipt abc","Next step")['status']=="COMPLETED_RECORDED"
    assert s.task_complete(a.tenant,project,"task-01","Receipt abc","Next step")['status']=="ALREADY_COMPLETED"
    assert s.task_list(a.tenant,project)[0]["state"]=="COMPLETED"
    s.archive_branch(a.tenant,project,"work-01","owner-approved")
    expect("BRANCH_ARCHIVED",lambda:s.task_add(a.tenant,project,"work-01","task-03","Cannot add"))
    assert s.restore_branch(a.tenant,project,"work-01","owner-approved")['status']=="RESTORED"
    assert s.task_add(a.tenant,project,"work-01","task-03","Can add")['status']=="RECORDED_NOT_DELIVERED"
