from __future__ import annotations

import time

import pytest

from pilot_mcp import server
from pilot_mcp.store import Principal, Store

PROJECT_ID = "g-p-" + "a" * 32


def setup_binding(tmp_path, monkeypatch, *, age=0):
    store = Store(tmp_path / "state.sqlite3")
    owner = Principal("ttl-owner", "ttl@example.test", time.time() + 3600, "test")
    store.set_voice(owner.tenant, True)
    bound = store.bind_project(owner.tenant, "Example", "/Example/", PROJECT_ID, None, "native readback")
    if age:
        with store.db() as c:
            c.execute("UPDATE project_bindings SET verified_at=? WHERE tenant=? AND binding_id=?",
                      (time.time() - age, owner.tenant, bound["binding_id"]))
            c.commit()
    monkeypatch.setattr(server, "store", store)
    monkeypatch.setattr(server, "identity", lambda: owner)
    calls = []

    def fake_http(tenant, operation, args=None, timeout=120):
        calls.append((operation, dict(args or {})))
        if operation == "projects":
            return {"status": "OK", "projects": [{"name": "Example", "project_id": PROJECT_ID}]}
        if operation == "chats":
            return {"status": "OK", "chats": [], "count": 0}
        return {"status": "OK"}

    monkeypatch.setattr(server, "voice_http_call", fake_http)
    return store, owner, calls, bound


def test_fresh_verified_binding_skips_pins_for_read(tmp_path, monkeypatch):
    store, owner, calls, bound = setup_binding(tmp_path, monkeypatch)
    result = server._resolve_project_id(owner.tenant, "Example", read_only=True)
    assert result["status"] == "OK"
    assert result["project_id_verified"] is True
    assert result["verification_source"] == "verified_binding_ttl"
    assert calls == []


def test_expired_binding_performs_live_uncached_pins_and_refreshes_timestamp(tmp_path, monkeypatch):
    store, owner, calls, bound = setup_binding(
        tmp_path, monkeypatch, age=server.PROJECT_BINDING_VERIFY_TTL_SECONDS + 1)
    before = store.resolve_project_binding(owner.tenant, "Example")["verified_at"]
    result = server._resolve_project_id(owner.tenant, "Example", read_only=True)
    after = store.resolve_project_binding(owner.tenant, "Example")["verified_at"]
    assert result["status"] == "OK"
    assert result["verification_source"] == "live_pins_readback"
    assert calls == [("projects", {})]
    assert after > before


def test_fresh_true_forces_live_pins_even_inside_ttl(tmp_path, monkeypatch):
    store, owner, calls, bound = setup_binding(tmp_path, monkeypatch)
    result = server.voice_chats(project_name="Example", fresh=True)
    assert result["status"] == "OK"
    assert calls == [("projects", {}), ("chats", {"project_id": PROJECT_ID})]


def test_write_resolution_forces_live_pins_even_inside_ttl(tmp_path, monkeypatch):
    store, owner, calls, bound = setup_binding(tmp_path, monkeypatch)
    result = server._resolve_project_id(owner.tenant, "Example", read_only=False)
    assert result["status"] == "OK"
    assert calls == [("projects", {})]


def test_voice_create_mutation_revalidates_fresh_binding(tmp_path, monkeypatch):
    store, owner, calls, bound = setup_binding(tmp_path, monkeypatch)

    class FakeQueue:
        def submit(self, tenant, action, target, payload, approval):
            return {"status": "QUEUED_DURABLE", "task_id": payload["task_id"], "target": target}

        def launch(self, tenant, task_id):
            return {"status": "DISPATCH_ACCEPTED", "delivery_confirmed": False}

    monkeypatch.setattr(server, "live_queue", FakeQueue())
    result = server.voice_create(project_name="Example", instruction="Create a test chat",
                                 owner_approval_ref="owner approval")
    assert result["status"] == "QUEUED_DURABLE"
    assert calls == [("projects", {})]


def test_live_refresh_preserves_binding_identity_and_references(tmp_path, monkeypatch):
    store, owner, calls, bound = setup_binding(tmp_path, monkeypatch)
    before = store.resolve_project_binding(owner.tenant, "Example")
    store.refresh_project_binding_verification(owner.tenant, bound["binding_id"], PROJECT_ID)
    after = store.resolve_project_binding(owner.tenant, "Example")
    for key in ("binding_id", "project_name", "library_root", "chatgpt_project_id", "space_id", "verification_ref"):
        assert after[key] == before[key]
    assert after["verified_at"] >= before["verified_at"]


@pytest.mark.parametrize("timestamp_kind", ["future", "zero"])
def test_invalid_or_future_binding_timestamp_fails_closed(tmp_path, monkeypatch, timestamp_kind):
    store, owner, calls, bound = setup_binding(tmp_path, monkeypatch)
    value = time.time() + 60 if timestamp_kind == "future" else 0
    with store.db() as c:
        c.execute("UPDATE project_bindings SET verified_at=? WHERE tenant=? AND binding_id=?",
                  (value, owner.tenant, bound["binding_id"]))
        c.commit()
    result = server._resolve_project_id(owner.tenant, "Example", read_only=True)
    assert result["status"] == "OK"
    assert calls == [("projects", {})]


def test_mismatch_fails_closed_and_does_not_refresh_timestamp(tmp_path, monkeypatch):
    store, owner, calls, bound = setup_binding(
        tmp_path, monkeypatch, age=server.PROJECT_BINDING_VERIFY_TTL_SECONDS + 1)
    before = store.resolve_project_binding(owner.tenant, "Example")["verified_at"]

    def mismatch(tenant, operation, args=None, timeout=120):
        calls.append((operation, dict(args or {})))
        return {"status": "OK", "projects": [{"name": "Example", "project_id": "g-p-" + "b" * 32}]}

    monkeypatch.setattr(server, "voice_http_call", mismatch)
    result = server._resolve_project_id(owner.tenant, "Example", read_only=True)
    after = store.resolve_project_binding(owner.tenant, "Example")["verified_at"]
    assert result["status"] == "PROJECT_BINDING_STALE"
    assert result["cause"] == "PROJECT_ID_NAME_MISMATCH"
    assert calls == [("projects", {})]
    assert after == before


def test_voice_response_is_documented_compatibility_alias():
    assert "backward-compatible alias" in (server.voice_response.__doc__ or "").lower()
    assert "do not call both" in (server.voice_response.__doc__ or "").lower()
    assert "do not follow with voice_response" in (server.voice_read.__doc__ or "").lower()
    assert "voice_response is a backward-compatible alias" in server.mcp.instructions
    assert "Call voice_read once" in server.orchestration_help()["chat_read_guidance"]
