"""Project-name registry, instruction independence and name-based CWA routing."""
from __future__ import annotations

import time

import pytest

from pilot_mcp.client_library import client_plan
from pilot_mcp.live_queue import failure_diagnostics
from pilot_mcp.store import PilotError, Principal, Store

PROJECT_ID = "g-p-6adfaa08c9d08191926157dad198241c"
CHAT_ID = "12345678-1234-1234-1234-123456789abc"


def test_registry_normalizes_names_and_is_tenant_scoped(tmp_path):
    store = Store(tmp_path / "state.sqlite3")
    first = store.bind_project("tenant-one", "Orchestration", "/Orchestration/",
                               PROJECT_ID, "space-old", "native Library, CWA and Space readback")
    assert first["status"] == "BOUND"
    resolved = store.resolve_project_binding("tenant-one", "  orchestration  ")
    assert resolved["binding_id"] == first["binding_id"]
    assert resolved["library_root"] == "/Orchestration/"
    assert resolved["chatgpt_project_id"] == PROJECT_ID
    assert resolved["space_id"] == "space-old"
    assert store.list_project_bindings("tenant-two") == []
    with pytest.raises(PilotError) as error:
        store.resolve_project_binding("tenant-two", "Orchestration")
    assert error.value.code == "PROJECT_BINDING_NOT_FOUND"
    with pytest.raises(PilotError) as error:
        store.bind_project("tenant-one", "ORCHESTRATION", "/Other/", None, None, "conflict")
    assert error.value.code == "BINDING_CONFLICT"
    with pytest.raises(PilotError) as error:
        store.bind_project("tenant-one", "Other", "/Other/", PROJECT_ID, None, "conflict")
    assert error.value.code == "BINDING_CONFLICT"
    with pytest.raises(PilotError) as error:
        store.bind_project("tenant-one", "Orchestration", "/Orchestration/", None, "space-new", "conflict")
    assert error.value.code == "BINDING_CONFLICT"
    # The same logical Library root may be used by a different tenant.
    assert store.bind_project("tenant-two", "Orchestration", "/Orchestration/",
                              None, None, "tenant-two native readback")["status"] == "BOUND"


def test_registry_requires_verified_root_and_reference(tmp_path):
    store = Store(tmp_path / "state.sqlite3")
    for root in ("relative/path", "/", "/safe/../escape/", "/bad\\path/"):
        with pytest.raises(PilotError):
            store.bind_project("tenant", "Example", root, None, None, "verified")
    with pytest.raises(PilotError) as error:
        store.bind_project("tenant", "Example", "/Example/", None, None, "")
    assert error.value.code == "VERIFICATION_REQUIRED"


def test_bootstrap_does_not_depend_on_project_instruction_presence():
    # Instruction presence/content is intentionally not an input to the plan.
    for name, root in (("Existing project with platform instructions", "/Existing/"),
                       ("New project without platform instructions", "/New/")):
        plan = client_plan("PROJECT_BOOTSTRAP", root, project_name=name)
        assert plan["status"] == "CLIENT_ACTION_REQUIRED"
        assert plan["project_instructions"] == "NOT_REQUIRED_NOT_READ"
        assert plan["project_root"] == root
        assert plan["project_name"] == name
        assert plan["executed"] is False
        assert not any("project_instructions" in str(value).lower() and "not_required" not in str(value).lower()
                       for value in plan.get("project_instruction_payload", []))
    missing = client_plan("PROJECT_BOOTSTRAP")
    assert missing["status"] == "PROJECT_NAME_REQUIRED"
    assert "ID" in missing["message"]


def test_failure_diagnostics_does_not_extract_instruction_presence():
    result = {"status": "FAILED", "cwa_observation": {
        "confirmed": False, "project_instructions_present": True, "error_body_present": True}}
    detail = failure_diagnostics(result)
    observed = detail.get("cwa_diagnostics", {})
    assert "project_instructions_present" not in observed
    assert observed["confirmed"] is False
    assert observed["error_body_present"] is True


def test_mcp_registry_tools_bootstrap_and_tenant_isolation(tmp_path, monkeypatch):
    from pilot_mcp import server

    store = Store(tmp_path / "state.sqlite3")
    owner = Principal("google-sub-owner", "owner@example.test", time.time() + 60, "test")
    other = Principal("google-sub-other", "other@example.test", time.time() + 60, "test")
    monkeypatch.setattr(server, "store", store)
    monkeypatch.setattr(server, "identity", lambda: owner)

    bound = server.project_registry_bind("Orchestration", "/Orchestration/",
                                         "Native Library folder readback; CWA project list readback")
    assert bound["status"] == "BOUND"
    resolved = server.project_registry_resolve(" orchestration ")
    assert resolved["status"] == "OK"
    assert resolved["binding"]["library_root"] == "/Orchestration/"
    bootstrapped = server.project_bootstrap(project_name="Orchestration")
    assert bootstrapped["status"] == "CLIENT_ACTION_REQUIRED"
    assert bootstrapped["project_root"] == "/Orchestration/"
    assert bootstrapped["project_instructions"] == "NOT_REQUIRED_NOT_READ"
    created = server.project_create("New Project Without Instructions")
    assert created["status"] == "PROJECT_BINDING_REQUIRED"
    assert created["project_instructions"] == "NOT_REQUIRED_NOT_READ"

    monkeypatch.setattr(server, "identity", lambda: other)
    isolated = server.project_registry_resolve("Orchestration")
    assert isolated["status"] == "PROJECT_BINDING_NOT_FOUND"
    assert server.project_registry_list()["bindings"] == []


def test_registry_verifies_exact_chatgpt_project_id_before_binding(tmp_path, monkeypatch):
    from pilot_mcp import server

    store = Store(tmp_path / "state.sqlite3")
    owner = Principal("google-sub-owner", "owner@example.test", time.time() + 60, "test")
    store.set_voice(owner.tenant, True)
    monkeypatch.setattr(server, "store", store)
    monkeypatch.setattr(server, "identity", lambda: owner)
    monkeypatch.setattr(server, "voice_http_call", lambda tenant, operation, args=None, timeout=120: {
        "status": "OK", "projects": [{"name": "Orchestration", "project_id": PROJECT_ID}]})

    result = server.project_registry_bind("Orchestration", "/Orchestration/",
                                          "Native Library readback", PROJECT_ID)
    assert result["status"] == "BOUND"
    mismatch = server.project_registry_bind("Other", "/Other/", "Native Library readback", PROJECT_ID)
    assert mismatch["status"] == "PROJECT_ID_NAME_MISMATCH"
    assert len(store.list_project_bindings(owner.tenant)) == 1


def test_voice_create_and_continue_resolve_project_name_internally(tmp_path, monkeypatch):
    from pilot_mcp import server

    store = Store(tmp_path / "state.sqlite3")
    owner = Principal("google-sub-owner", "owner@example.test", time.time() + 60, "test")
    store.set_voice(owner.tenant, True)
    store.bind_project(owner.tenant, "Orchestration", "/Orchestration/", None, None,
                       "Native Library root readback")
    monkeypatch.setattr(server, "store", store)
    monkeypatch.setattr(server, "identity", lambda: owner)
    monkeypatch.setattr(server, "voice_http_call", lambda tenant, operation, args=None, timeout=120: {
        "status": "OK", "projects": [{"name": "Orchestration", "project_id": PROJECT_ID}]})

    captured = []

    class FakeQueue:
        def submit(self, tenant, action, target, payload, approval):
            captured.append((tenant, action, target, dict(payload), approval))
            return {"status": "QUEUED_DURABLE", "task_id": payload["task_id"], "target": target}

        def launch(self, tenant, task_id):
            return {"status": "DISPATCH_ACCEPTED", "delivery_confirmed": False}

    monkeypatch.setattr(server, "live_queue", FakeQueue())
    created = server.voice_create(project_name="Orchestration", instruction="Create release chat",
                                  owner_approval_ref="owner direct instruction")
    assert created["status"] == "QUEUED_DURABLE"
    assert created["project_name"] == "Orchestration"
    assert created["project_binding_id"]
    assert created["target"] == f"https://chatgpt.com/g/{PROJECT_ID}/project"
    assert "project_id" not in created
    assert "project_instructions" not in captured[0][3]
    assert store.resolve_project_binding(owner.tenant, "Orchestration")["chatgpt_project_id"] == PROJECT_ID

    continued = server.voice_submit(action="send_chat", project_name="Orchestration", chat_id=CHAT_ID,
                                    instruction="Continue the release chat", owner_approval_ref="owner direct instruction")
    assert continued["status"] == "QUEUED_DURABLE"
    assert continued["project_name"] == "Orchestration"
    assert captured[1][2] == f"https://chatgpt.com/g/{PROJECT_ID}/c/{CHAT_ID}"
    assert "project_instructions" not in captured[1][3]


def test_voice_name_resolution_fails_closed_on_ambiguous_provider_names(tmp_path, monkeypatch):
    from pilot_mcp import server

    store = Store(tmp_path / "state.sqlite3")
    owner = Principal("google-sub-owner", "owner@example.test", time.time() + 60, "test")
    store.set_voice(owner.tenant, True)
    store.bind_project(owner.tenant, "Orchestration", "/Orchestration/", None, None,
                       "Native Library root readback")
    monkeypatch.setattr(server, "store", store)
    monkeypatch.setattr(server, "identity", lambda: owner)
    monkeypatch.setattr(server, "voice_http_call", lambda tenant, operation, args=None, timeout=120: {
        "status": "OK", "projects": [
            {"name": "Orchestration", "project_id": PROJECT_ID},
            {"name": "Orchestration", "project_id": "g-p-" + "a" * 32}]})
    result = server.voice_create(project_name="Orchestration", instruction="No send",
                                 owner_approval_ref="owner direct instruction")
    assert result["status"] == "PROJECT_NAME_AMBIGUOUS"


def test_mcp_project_name_tools_and_protocol_routing(tmp_path, monkeypatch):
    import asyncio
    from fastmcp import Client
    from pilot_mcp import server

    store = Store(tmp_path / "state.sqlite3")
    owner = Principal("google-sub-owner", "owner@example.test", time.time() + 60, "test")
    store.set_voice(owner.tenant, True)
    monkeypatch.setattr(server, "store", store)
    monkeypatch.setattr(server, "identity", lambda: owner)
    monkeypatch.setattr(server, "voice_http_call", lambda tenant, operation, args=None, timeout=120: {
        "status": "OK", "projects": [{"name": "Orchestration", "project_id": PROJECT_ID}]})

    captured = []

    class FakeQueue:
        def submit(self, tenant, action, target, payload, approval):
            captured.append((action, target, dict(payload)))
            return {"status": "QUEUED_DURABLE", "task_id": payload["task_id"], "target": target}

        def launch(self, tenant, task_id):
            return {"status": "DISPATCH_ACCEPTED", "delivery_confirmed": False}

    monkeypatch.setattr(server, "live_queue", FakeQueue())

    async def check():
        async with Client(server.mcp) as client:
            names = {tool.name for tool in await client.list_tools()}
            assert {"project_registry_bind", "project_registry_resolve", "project_registry_list"} <= names
            bind = await client.call_tool("project_registry_bind", {
                "project_name": "Orchestration", "library_root": "/Orchestration/",
                "verification_ref": "Native Library and CWA readback", "chatgpt_project_id": PROJECT_ID})
            assert bind.data["status"] == "BOUND"
            resolved = await client.call_tool("project_registry_resolve", {"project_name": "Orchestration"})
            assert resolved.data["binding"]["chatgpt_project_id"] == PROJECT_ID
            bootstrap = await client.call_tool("project_bootstrap", {"project_name": "Orchestration"})
            assert bootstrap.data["status"] == "CLIENT_ACTION_REQUIRED"
            assert bootstrap.data["project_instructions"] == "NOT_REQUIRED_NOT_READ"
            dispatch = await client.call_tool("orchestration_dispatch", {
                "intent": "VERSION_CHECK", "project_name": "Orchestration", "adopted_version": "0.4.3"})
            assert dispatch.data["status"] == "CLIENT_ACTION_REQUIRED"
            assert dispatch.data["project_root"] == "/Orchestration/"
            assert dispatch.data["project_binding"]["chatgpt_project_id"] == PROJECT_ID
            created = await client.call_tool("voice_create", {
                "project_name": "Orchestration", "instruction": "Create release chat",
                "owner_approval_ref": "owner instruction"})
            assert created.data["status"] == "QUEUED_DURABLE"
            continued = await client.call_tool("voice_submit", {
                "action": "send_chat", "project_name": "Orchestration", "chat_id": CHAT_ID,
                "instruction": "Continue release chat", "owner_approval_ref": "owner instruction"})
            assert continued.data["status"] == "QUEUED_DURABLE"
            assert captured[0][1] == f"https://chatgpt.com/g/{PROJECT_ID}/project"
            assert captured[1][1] == f"https://chatgpt.com/g/{PROJECT_ID}/c/{CHAT_ID}"
            assert all("project_instructions" not in item[2] for item in captured)
            help_result = await client.call_tool("orchestration_help", {})
            assert help_result.data["project_instructions"] == "NOT_USED_AS_CONTROL_CONTEXT; EXPLICIT_PROJECT_API_TOOLS_ONLY"
            deprecated = await client.call_tool("project_convert_to_maestro", {
                "project_root": "/Orchestration/", "adopted_version": "0.4.3"})
            assert deprecated.data["status"] == "DEPRECATED"
    asyncio.run(check())


def test_registry_schema_version_is_additive(tmp_path):
    store = Store(tmp_path / "state.sqlite3")
    with store.db() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
        names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "project_bindings" in names
    assert "voice_tasks" in names
    assert "voice_receipts" in names


def test_legacy_voice_urls_and_chat_listing_do_not_require_project_name(tmp_path, monkeypatch):
    """Regression: legacy URL mode must not shadow target or project_id inside closures."""
    from pilot_mcp import server

    store = Store(tmp_path / "state.sqlite3")
    owner = Principal("google-sub-owner", "owner@example.test", time.time() + 60, "test")
    store.set_voice(owner.tenant, True)
    monkeypatch.setattr(server, "store", store)
    monkeypatch.setattr(server, "identity", lambda: owner)
    calls = []
    monkeypatch.setattr(server, "voice_http_call", lambda tenant, operation, args=None, timeout=120: (
        calls.append((operation,args)) or {"status":"OK","chats":[]}))

    class FakeQueue:
        def submit(self, tenant, action, target, payload, approval):
            calls.append((action,target))
            return {"status":"QUEUED_DURABLE","task_id":payload["task_id"]}

        def launch(self, tenant, task_id):
            return {"status":"DISPATCH_ACCEPTED","delivery_confirmed":False}

    monkeypatch.setattr(server, "live_queue", FakeQueue())
    target=f"https://chatgpt.com/g/{PROJECT_ID}/c/{CHAT_ID}"
    result=server.voice_submit(action="send_chat",target=target,instruction="continue",
                               owner_approval_ref="owner direct release authorization")
    assert result["status"]=="QUEUED_DURABLE"
    assert ("send_chat",target) in calls
    result=server.voice_submit(action="send_project",target=f"https://chatgpt.com/g/{PROJECT_ID}/project",
                               instruction="create",owner_approval_ref="owner direct release authorization")
    assert result["status"]=="QUEUED_DURABLE"
    assert server.voice_submit(action="send_chat",target="https://evil.example/c/invalid",
                               instruction="continue",owner_approval_ref="owner direct release authorization")["status"]=="INVALID_TARGET"
    assert server.voice_chats(project_id=PROJECT_ID)["status"]=="OK"
    assert ("chats",{"project_id":PROJECT_ID,"_maestro_cache_read":True}) in calls
    assert server.voice_chats()["status"]=="OK"
    assert ("chats",{"_maestro_cache_read":True}) in calls
