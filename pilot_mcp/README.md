# Orchestration MCP multiuser pilot

Source: `ilyasclick/orchestration` tag `v0.3.0`, commit `468d677b5bd9584f451544b517778732eb51e671`, source-available license 1.0. Bundled protocol 0.5.0; local /Orchestration/ pin remains 0.4.3. This code is an internal derivative, not a replacement for the published Skill.

## Product boundary

A FastMCP 4.2.4 server provides public version, help, published protocol and section resources. Private project state is a **new SQLite database**; it is not the user's ChatGPT Project or Library and cannot inspect, edit or sync those automatically. With verified allowlisted Google OAuth identity it supports create/list projects, create/list branches, append-only handoff, immutable project task records and evidence-based completion, status, explicitly approved branch archive/restore and per-user Voice opt-in. Recording a project task does not send a ChatGPT message. The server never accepts a tenant ID from a tool argument; tenant is derived from the verified Google subject. Project and branch queries are scoped by tenant in SQL.

Google OAuth is for MCP identity only. No official delegated API for existing ChatGPT chats has been configured or verified. `voice_connect`, `voice_status` and `voice_submit` fail closed with `AUTH_UNSUPPORTED` when enabled; `voice_submit` never queues or sends a live chat operation. No passwords, cookies, ChatGPT session data or tokens are accepted or stored. No Chrome, Xvfb, VNC, RDCX or native Automation is used.

The separate `Queue` / `MockTransport` contract implements immutable intents, per-tenant queues, manifests, detached sequential coordinator, shared provider pacing, 429 cooldown, append-only receipts and stop-on-unknown. It is only reachable through offline tests and a local CLI when `PILOT_MOCK_MODE=1`; production systemd fixes `PILOT_MOCK_MODE=0`. A mock receipt never proves delivery to ChatGPT.

## Deployment

Public HTTPS endpoint for **unauthenticated public protocol discovery only**: `https://code.tdrezerv.com/orchestration-mcp/mcp`. Loopback: `127.0.0.1:18960`. System user: `orch-mcp`. Source: `/opt/orchestration-mcp/source`. State: `/var/lib/orchestration-mcp/state.sqlite3`. Service: `orchestration-mcp.service`. TLS terminates at the existing code.tdrezerv.com nginx vhost; only the new exact path is added. Existing services and routes must be tested before and after deployment.

Without a separate Google OAuth client, **private project state is intentionally inaccessible**. `google-client.json` is absent; allowlist defaults empty. Do not reuse RDCX OAuth secrets. For full pilot acceptance, create a separate Google OAuth web client with redirect URI for the eventual dedicated OAuth origin, configure its client ID/secret in a root-owned 0600 file under `/etc/orchestration-mcp/`, configure `allowlist.json` with `allowed_emails` or `allowed_subjects`, and validate OAuth metadata and actual login with two consenting testers. A dedicated DNS/TLS hostname with root OAuth metadata paths is recommended: FastMCP OAuth discovery uses `/.well-known`, `/authorize`, `/token`, `/register` and `/auth/callback`. Do not expose those generic paths on the shared code.tdrezerv.com vhost without separate route approval. On a dedicated host use `PILOT_PUBLIC_URL=https://<dedicated-host>` and `PILOT_MCP_PATH=/mcp`. No client credential or account data belongs in Git.

## Client

In a supported ChatGPT workspace, Plugins -> Add custom MCP server -> HTTPS URL above -> inspect tools. Current no-auth discovery supports public protocol/version/help; private tools return `AUTH_REQUIRED`. This is **not** full authenticated client acceptance. Actual availability and write permissions depend on ChatGPT plan/workspace policy. No user should paste ChatGPT session information into any tool.

## Tests

`python -m pytest -q pilot_mcp/tests/test_pilot.py` from repository root, with FastMCP 4.2.4 installed. Tests cover two distinct Google-like principals (synthetic only), tenant SQL isolation, spoof attempts, expiry, revocation, per-tenant Voice toggle, duplicate task IDs/intents, independent queues, manifest hash, detached mock worker, shared cooldown and stop on unknown result. HTTP MCP initialize should be verified separately on loopback and HTTPS.

## Rollback

Before deployment, save the exact nginx vhost and service files and record hashes. To roll back: disable/stop **only** `orchestration-mcp.service`; remove **only** the new nginx include line and the new `/etc/nginx/snippets/orchestration-mcp.conf` after verifying they are unchanged; `nginx -t` then reload. Preserve `/var/lib/orchestration-mcp/` (history and receipts) and the source snapshot for forensic readback. Never stop or restart RDCX or OrchVoice for this rollback.

## Blockers

1. Google OAuth client, allowlist and two consenting real users not provisioned; live authenticated project-state test pending.
2. No supported delegated existing-ChatGPT-chat integration; Voice remains AUTH_UNSUPPORTED. Mock is not a workaround.
3. ChatGPT plugin connection test requires an eligible workspace/account and manual owner/tester installation; curl and FastMCP Client are not ChatGPT UI acceptance.
4. Dedicated OAuth hostname DNS/TLS not provisioned; current HTTPS route supports public protocol only.
