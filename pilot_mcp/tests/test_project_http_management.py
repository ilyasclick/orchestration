"""Tenant-scoped ChatGPT Project HTTP tools, backups and mutation guard tests."""
from __future__ import annotations

import asyncio
import copy
import importlib.util
import json
import sys
import time
import types
from pathlib import Path

import pytest

from pilot_mcp.store import Principal, Store

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"
PROJECT_ID = "g-p-6adfaa08c9d08191926157dad198241c"


def load_runner(monkeypatch):
    fake_transport = types.ModuleType("voice_http_transport")

    class HttpFailure(RuntimeError):
        def __init__(self, stage="test", code=None, category="HTTP_ERROR"):
            super().__init__(category)
            self.code = code
            self.category = category

    class UnusedClient:
        pass

    fake_transport.Client = UnusedClient
    fake_transport.HttpFailure = HttpFailure
    monkeypatch.setitem(sys.modules, "voice_http_transport", fake_transport)
    spec = importlib.util.spec_from_file_location("maestro_project_runner_test", DEPLOY / "maestro-voice-runner.py")
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module, HttpFailure


def sample_gizmo(instructions="old instructions"):
    return {
        "id": PROJECT_ID,
        "gizmo_type": "snorlax",
        "display": {
            "name": "HTTP API Test",
            "emoji": "test-emoji",
            "theme": "test-theme",
            "description": "immutable description",
        },
        "instructions": instructions,
        "memory_scope": "project_v2",
        "short_url": "/g/g-p-test/project",
        "is_archived": False,
        "created_at": "2026-12-01T00:00:00Z",
        "last_interacted_at": "2026-12-05T03:09:26Z",
        "version_updated_at": "2026-12-05T03:09:25Z",
    }


class FakeClient:
    def __init__(self, gizmo=None, *, patch_mutates=True, patch_error=None, create_error=None):
        self.gizmo = copy.deepcopy(gizmo or sample_gizmo())
        self.patch_mutates = patch_mutates
        self.patch_error = patch_error
        self.create_error = create_error
        self.calls = []
        self.create_count = 0
        self.projects_rows = []

    def projects(self):
        return {"status": "OK", "projects": copy.deepcopy(self.projects_rows)}

    def req(self, method, path, payload=None, expected=(200,), *, return_status=False):
        self.calls.append((method, path, copy.deepcopy(payload)))
        if method == "GET" and path == "/backend-api/pins":
            return [
                {"item_type": "project", "item": {"gizmo": {
                    "id": row["project_id"], "display": {"name": row["name"]}
                }}}
                for row in self.projects_rows
            ]
        if method == "GET" and path == f"/backend-api/gizmos/{PROJECT_ID}":
            return {"gizmo": copy.deepcopy(self.gizmo)}
        if method == "PATCH" and path == f"/backend-api/projects/{PROJECT_ID}":
            if self.patch_mutates:
                self.gizmo["instructions"] = payload["instructions"]
                self.gizmo["last_interacted_at"] = "2026-12-05T03:10:00Z"
                self.gizmo["version_updated_at"] = "2026-12-05T03:10:00Z"
            if self.patch_error:
                raise self.patch_error
            return (200, {}) if return_status else {}
        if method == "POST" and path == "/backend-api/projects":
            self.create_count += 1
            if self.create_error:
                raise self.create_error
            self.gizmo = sample_gizmo("")
            self.gizmo["display"]["name"] = payload["name"]
            self.gizmo["memory_scope"] = payload["memory_scope"]
            return (200, {"resource": {"gizmo": {"id": PROJECT_ID}}}) if return_status else {"resource": {"gizmo": {"id": PROJECT_ID}}}
        raise AssertionError((method, path, payload))


def test_project_metadata_read_is_exact_and_instruction_opt_in(monkeypatch, tmp_path):
    runner, _ = load_runner(monkeypatch)
    monkeypatch.setattr(runner, "BASE", tmp_path)
    client = FakeClient()
    omitted = runner.project_get(client, {"project_id": PROJECT_ID})
    assert omitted["status"] == "OK"
    assert omitted["project_id"] == PROJECT_ID
    assert omitted["name"] == "HTTP API Test"
    assert omitted["instructions_included"] is False
    assert "instructions" not in omitted
    included = runner.project_get(client, {"project_id": PROJECT_ID, "include_instructions": True})
    assert included["instructions"] == "old instructions"
    assert included["instruction_data_policy"] == "EXPLICIT_PROJECT_DATA_ONLY_NOT_MAESTRO_CONTROL_CONTEXT"
    assert all(call[0] == "GET" for call in client.calls)


def test_instructions_can_be_cleared_with_backup_and_stable_metadata_readback(monkeypatch, tmp_path):
    runner, _ = load_runner(monkeypatch)
    monkeypatch.setattr(runner, "BASE", tmp_path)
    client = FakeClient()
    before = copy.deepcopy(client.gizmo)
    result = runner.project_instructions_set(client, {
        "project_id": PROJECT_ID,
        "operation_id": "clear-test-20261205",
        "owner_approval_ref": "owner direct test approval",
        "instructions": "",
    })
    assert result["status"] == "DONE"
    assert result["http_status"] == 200
    assert result["readback_confirmed"] is True
    assert result["preserved_fields_confirmed"] is True
    assert client.gizmo["instructions"] == ""
    assert client.gizmo["display"] == before["display"]
    assert client.gizmo["memory_scope"] == before["memory_scope"]
    assert result["backup_ref"].startswith("project-instructions-backups/")
    backup_path = tmp_path / result["backup_ref"]
    assert backup_path.stat().st_mode & 0o777 == 0o600
    backup = json.loads(backup_path.read_text())
    assert backup["gizmo"]["instructions"] == "old instructions"
    assert result["backup_sha256"]
    patch_calls = [call for call in client.calls if call[0] == "PATCH"]
    assert len(patch_calls) == 1
    body = patch_calls[0][2]
    assert body == {
        "name": "HTTP API Test", "instructions": "",
        "emoji": "test-emoji", "theme": "test-theme",
    }
    replay = runner.project_instructions_set(client, {
        "project_id": PROJECT_ID,
        "operation_id": "clear-test-20261205",
        "owner_approval_ref": "owner direct test approval",
        "instructions": "",
    })
    assert replay["status"] == "ALREADY_RECORDED"
    assert len([call for call in client.calls if call[0] == "PATCH"]) == 1


def test_instructions_backup_can_be_restored_without_exposing_backup_text(monkeypatch, tmp_path):
    runner, _ = load_runner(monkeypatch)
    monkeypatch.setattr(runner, "BASE", tmp_path)
    client = FakeClient(gizmo=sample_gizmo(""))
    first = runner.project_instructions_set(client, {
        "project_id": PROJECT_ID, "operation_id": "set-text-20261205",
        "owner_approval_ref": "owner direct test approval", "instructions": "temporary test text",
    })
    assert first["status"] == "DONE"
    restored = runner.project_instructions_set(client, {
        "project_id": PROJECT_ID, "operation_id": "restore-text-20261205",
        "owner_approval_ref": "owner direct rollback approval",
        "restore_backup_ref": first["backup_ref"],
        "restore_backup_sha256": first["backup_sha256"],
    })
    assert restored["status"] == "DONE"
    assert client.gizmo["instructions"] == ""
    assert restored["backup_ref"] != first["backup_ref"]


def test_server_managed_project_timestamps_do_not_fail_immutable_field_check(monkeypatch, tmp_path):
    runner, _ = load_runner(monkeypatch)
    monkeypatch.setattr(runner, "BASE", tmp_path)
    client = FakeClient()
    before = copy.deepcopy(client.gizmo)
    result = runner.project_instructions_set(client, {
        "project_id": PROJECT_ID, "operation_id": "timestamp-test-20261205",
        "owner_approval_ref": "owner direct test approval", "instructions": "timestamp check",
    })
    assert result["status"] == "DONE"
    assert result["preserved_fields_confirmed"] is True
    assert client.gizmo["last_interacted_at"] != before["last_interacted_at"]
    assert client.gizmo["version_updated_at"] != before["version_updated_at"]
    assert client.gizmo["display"] == before["display"]


def test_uncertain_patch_is_readback_only_and_never_repeated(monkeypatch, tmp_path):
    runner, HttpFailure = load_runner(monkeypatch)
    monkeypatch.setattr(runner, "BASE", tmp_path)
    client = FakeClient(patch_mutates=True, patch_error=HttpFailure(code=500, category="SERVER_ERROR"))
    result = runner.project_instructions_set(client, {
        "project_id": PROJECT_ID, "operation_id": "uncertain-20261205",
        "owner_approval_ref": "owner direct test approval", "instructions": "temporary test text",
    })
    assert result["status"] == "DONE"
    assert result["reconciled_read_only"] is True
    assert len([call for call in client.calls if call[0] == "PATCH"]) == 1
    replay = runner.project_instructions_set(client, {
        "project_id": PROJECT_ID, "operation_id": "uncertain-20261205",
        "owner_approval_ref": "owner direct test approval", "instructions": "temporary test text",
    })
    assert replay["status"] == "ALREADY_RECORDED"
    assert len([call for call in client.calls if call[0] == "PATCH"]) == 1


def test_uncertain_patch_without_readback_change_is_not_retried(monkeypatch, tmp_path):
    runner, HttpFailure = load_runner(monkeypatch)
    monkeypatch.setattr(runner, "BASE", tmp_path)
    client = FakeClient(patch_mutates=False, patch_error=HttpFailure(code=500, category="SERVER_ERROR"))
    args = {
        "project_id": PROJECT_ID, "operation_id": "uncertain-nochange-20261205",
        "owner_approval_ref": "owner direct test approval", "instructions": "temporary test text",
    }
    result = runner.project_instructions_set(client, args)
    assert result["status"] == "FAILED_NO_SIDE_EFFECT"
    assert result["readback_confirmed"] is True
    assert len([call for call in client.calls if call[0] == "PATCH"]) == 1
    replay = runner.project_instructions_set(client, args)
    assert replay["status"] == "ALREADY_RECORDED"
    assert len([call for call in client.calls if call[0] == "PATCH"]) == 1


def test_project_create_uses_empty_instructions_and_is_idempotent(monkeypatch, tmp_path):
    runner, _ = load_runner(monkeypatch)
    monkeypatch.setattr(runner, "BASE", tmp_path)
    client = FakeClient()
    client.projects_rows = []
    result = runner.project_create(client, {
        "name": "Maestro API Test Project",
        "operation_id": "create-test-20261205",
        "owner_approval_ref": "owner direct test approval",
        "memory_scope": "project_v2",
    })
    assert result["status"] == "DONE"
    assert result["project_id"] == PROJECT_ID
    assert result["gizmo_type"] == "snorlax"
    assert result["instructions_empty"] is True
    post = [call for call in client.calls if call[0] == "POST"]
    assert len(post) == 1
    assert post[0][2] == {
        "name": "Maestro API Test Project", "instructions": "", "memory_scope": "project_v2"
    }
    replay = runner.project_create(client, {
        "name": "Maestro API Test Project",
        "operation_id": "create-test-20261205",
        "owner_approval_ref": "owner direct test approval",
        "memory_scope": "project_v2",
    })
    assert replay["status"] == "ALREADY_RECORDED"
    assert len([call for call in client.calls if call[0] == "POST"]) == 1


def test_uncertain_project_create_is_reconciled_read_only_and_never_reposted(monkeypatch, tmp_path):
    runner, HttpFailure = load_runner(monkeypatch)
    monkeypatch.setattr(runner, "BASE", tmp_path)
    client = FakeClient(create_error=HttpFailure(code=500, category="SERVER_ERROR"))
    args = {
        "name": "Uncertain Maestro Project",
        "operation_id": "uncertain-create-20261205",
        "owner_approval_ref": "owner direct test approval",
        "memory_scope": "project_v2",
    }
    result = runner.project_create(client, args)
    assert result["status"] == "NEEDS_RECONCILIATION"
    assert client.create_count == 1
    replay = runner.project_create(client, args)
    assert replay["status"] == "NEEDS_RECONCILIATION"
    assert client.create_count == 1


def test_project_api_curl_guard_is_narrow_and_preserves_chat_mutations(monkeypatch):
    fake_rate = types.ModuleType("voice_http_rate")

    class RateUnavailable(RuntimeError):
        pass

    fake_rate.RateUnavailable = RateUnavailable
    monkeypatch.setitem(sys.modules, "voice_http_rate", fake_rate)
    spec = importlib.util.spec_from_file_location("maestro_project_gate_test", DEPLOY / "voice_http_curl_gate.py")
    gate = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(gate)

    def call(method, path, body=None):
        args = ["--data-binary", json.dumps(body)] if body is not None else []
        return gate.enforce_chat_mutation(method, "https://chatgpt.com" + path, args)

    call("GET", f"/backend-api/gizmos/{PROJECT_ID}")
    with pytest.raises(RateUnavailable, match="PROJECT_MUTATION_NOT_ALLOWED"):
        call("POST", f"/backend-api/gizmos/{PROJECT_ID}", {"instructions": "not allowed"})
    call("POST", "/backend-api/projects", {
        "name": "Guard Test", "instructions": "", "memory_scope": "project_v2"
    })
    with pytest.raises(RateUnavailable, match="PROJECT_CREATE_CONTRACT_REJECTED"):
        call("POST", "/backend-api/projects", {
            "name": "Guard Test", "instructions": "not empty", "memory_scope": "project_v2"
        })
    call("PATCH", f"/backend-api/projects/{PROJECT_ID}", {
        "name": "Guard Test", "instructions": "", "emoji": None, "theme": None
    })
    with pytest.raises(RateUnavailable, match="PROJECT_UPDATE_CONTRACT_REJECTED"):
        call("PATCH", f"/backend-api/projects/{PROJECT_ID}", {
            "name": "Guard Test", "instructions": "", "emoji": None, "theme": None,
            "description": "not allowed",
        })
    with pytest.raises(RateUnavailable, match="PROJECT_MUTATION_NOT_ALLOWED"):
        call("PUT", f"/backend-api/projects/{PROJECT_ID}", {
            "name": "Guard Test", "instructions": "", "emoji": None, "theme": None
        })
    call("PATCH", "/backend-api/conversation/12345678-1234-1234-1234-123456789abc", {
        "title": "Renamed"
    })
    call("PATCH", "/backend-api/conversation/12345678-1234-1234-1234-123456789abc", {
        "is_archived": True
    })
    with pytest.raises(RateUnavailable, match="CHAT_DELETE_USER_UI_ONLY"):
        call("DELETE", f"/backend-api/projects/{PROJECT_ID}")


def test_mcp_tools_are_tenant_guarded_and_library_project_create_is_unchanged(tmp_path, monkeypatch):
    from pilot_mcp import server

    store = Store(tmp_path / "state.sqlite3")
    owner = Principal("google-sub-owner", "owner@example.test", time.time() + 60, "test")
    store.set_voice(owner.tenant, True)
    monkeypatch.setattr(server, "store", store)
    monkeypatch.setattr(server, "identity", lambda: owner)
    calls = []

    def fake_call(tenant, operation, args=None, timeout=120):
        calls.append((tenant, operation, args, timeout))
        return {"status": "OK", "project_id": PROJECT_ID, "transport": "CWA_DIRECT_HTTP"}

    monkeypatch.setattr(server, "voice_http_call", fake_call)
    metadata = server.voice_project_get(PROJECT_ID)
    assert metadata["status"] == "OK"
    assert calls[-1][0] == owner.tenant
    assert calls[-1][1] == "project_get"
    assert calls[-1][2]["include_instructions"] is False

    cleared = server.voice_project_instructions_set(
        PROJECT_ID, "clear-operation-20261205", "owner direct authorization", instructions=""
    )
    assert cleared["status"] == "OK"
    assert calls[-1][1] == "project_instructions_set"
    assert calls[-1][2]["instructions"] == ""

    created = server.voice_project_create(
        "Maestro API Test", "create-operation-20261205", "owner direct authorization"
    )
    assert created["status"] == "OK"
    assert calls[-1][1] == "project_create"
    assert calls[-1][2]["memory_scope"] == "project_v2"

    library = server.project_create("new-library-project")
    assert library["status"] == "PROJECT_BINDING_REQUIRED"
    assert calls[-1][1] == "project_create"
    assert calls[-1][2]["name"] == "Maestro API Test"

    monkeypatch.setattr(server, "identity", lambda: Principal("google-sub-other", "other@example.test", time.time() + 60, "test"))
    assert server.voice_project_get(PROJECT_ID)["status"] == "VOICE_DISABLED"


def test_mcp_tool_catalog_exposes_the_three_project_api_tools(tmp_path, monkeypatch):
    import asyncio
    from fastmcp import Client
    from pilot_mcp import server

    store = Store(tmp_path / "state.sqlite3")
    owner = Principal("google-sub-owner", "owner@example.test", time.time() + 60, "test")
    monkeypatch.setattr(server, "store", store)
    monkeypatch.setattr(server, "identity", lambda: owner)

    async def check():
        async with Client(server.mcp) as client:
            names = {tool.name for tool in await client.list_tools()}
            assert {"voice_project_get", "voice_project_instructions_set", "voice_project_create"} <= names
            catalog = await client.call_tool("orchestration_tool_catalog", {})
            assert set(catalog.data["chatgpt_project_management_tools"]) == {
                "voice_project_get", "voice_project_instructions_set", "voice_project_create"
            }
    asyncio.run(check())


def test_broker_allowlist_contains_only_the_new_explicit_project_operations():
    spec = importlib.util.spec_from_file_location("maestro_project_broker_test", DEPLOY / "maestro-voice-broker.py")
    broker = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(broker)
    assert {"project_get", "project_instructions_set", "project_create"} <= broker.OPS
    assert "create" in broker.OPS
