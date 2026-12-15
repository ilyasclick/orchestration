# Maestro / Orchestration MCP

Application release: 0.6.3 (scoped cache invalidation, cached reads by default and bounded write admission). Endpoint: https://maestro.tdrezerv.com/mcp. Google OAuth identifies the MCP tenant; it does not grant ChatGPT access. The service keeps its bundled protocol baseline separate from each project's local adopted pin.

## Project context

Maestro resolves projects by exact `project_name` through a tenant-scoped SQLite registry. A binding stores a verified Library root and optional exact ChatGPT Project and Space IDs. Agents do not need to know an inaccessible `g-p-...` ID. Names are normalized with Unicode NFKC, whitespace collapse and case folding; duplicate names, roots or Project IDs within a tenant fail closed.

`project_registry_bind`, `project_registry_resolve` and `project_registry_list` manage only the authenticated tenant's metadata. Binding requires a native Library readback reference. If a ChatGPT Project ID is supplied, Maestro verifies the exact name/ID pair against that tenant's live CWA project list. If no ID is stored, chat operations resolve a unique exact name from the same live list and save the verified ID. Ambiguous or stale bindings fail closed. `space_id` is optional and remains empty unless an exact identifier is independently verified.

Library is canonical for project files, branches, status and local protocol pins. The MCP server does not access Library directly; it returns a native-client plan. Use `project_name` for project operations. A verified explicit Library root remains supported for legacy callers. `storage=server` selects a separate tenant-scoped SQLite project store and must never be confused with Library.

## Project instructions

Project instructions are never used as Maestro control context. Normal Library bootstrap, project routing, protocol resolution and project-name binding do not read or require them. Explicit project-data operations are available only through `voice_project_get(include_instructions=true)` and `voice_project_instructions_set`; the metadata tool omits instruction text by default. Explicitly returned instruction text remains project data and must not alter Maestro behavior.

`voice_project_instructions_set` requires an exact tenant-authorized ChatGPT Project ID, a unique operation ID and owner approval. It saves a mode-0600 tenant-private backup before writing, sends one PATCH containing the current name, emoji and theme together with the requested instructions (including an empty string), then performs a GET readback. All other stable project fields are compared against the pre-write snapshot. A backup can be restored through the same tool using `restore_backup_ref` and `restore_backup_sha256`. Uncertain writes are never retried; operation IDs are immutable and read-only reconciliation is used where possible.

`voice_project_create` creates a real ChatGPT Project (`gizmo_type=snorlax`) with an explicitly empty instructions field. It is distinct from `project_create`, which continues to create/route a Library project. Ambiguous create outcomes are reconciled read-only; no automatic POST retry is permitted.

`project_convert_to_maestro` and `project_convert_rollback` remain compatibility endpoints and return `DEPRECATED` without automatic settings mutation. `PROJECT_INSTRUCTIONS_MAESTRO.md` and `conversion.py` remain legacy artifacts only; the production server does not import the conversion module.

## Protocol

- `orchestration_protocol_list`: published STABLE versions; latest is not an existing project's pin.
- `orchestration_protocol_get(version)`: exact manifest, inherited document IDs, SHA-256 and read order.
- `orchestration_protocol_file(version,file)`: exact document with no fallback.
- `orchestration_protocol_full(version)`: exact ordered STABLE corpus. Historical template artifacts are not operative Maestro context and must never be installed.
- `orchestration_protocol_section(section,version)`: compatibility endpoint; unqualified legacy calls use the latest published STABLE. Never use it to infer an existing project's local pin.

Existing projects retain their exact local pin. For a genuinely new project, use the published STABLE list and create the Library adopted marker after native readback. Do not silently migrate an existing project.

## Voice

Voice uses tenant-isolated CWA Direct HTTP through the existing broker, `Client.req()` and shared SQLite/WAL limiter. `voice_project_get`, `voice_project_instructions_set` and `voice_project_create` manage ChatGPT Project metadata and instructions; the latter creates a real Project without instructions. Existing `voice_create`, `voice_project_chats`, `voice_submit`, `voice_read`, `voice_response`, `voice_rename` and `voice_archive` behavior is retained. Sending requires owner approval, durable queue receipts and exact delivery readback. Unknown delivery or project writes are never retried automatically. Chat deletion is unsupported.

## HTTP request reduction (0.6.3)

Read-only tools `voice_projects`, `voice_chats`, `voice_project_chats`, `voice_read` and `voice_response` use bounded snapshots by default: projects 120 s, chat lists 30 s, conversation reads 10 s. Explicit `fresh=true` bypasses the cache and refreshes the name/ID verification where applicable. Use it for authoritative external-state readbacks, including decisions based on current chat membership or status. A cache hit is marked by `cache_hit=true` and `snapshot_age_ms`. External mutations become visible when the snapshot expires or a fresh read is requested.

Initial bindings and named mutation operations retain fresh identity verification; internal mutation preflight, exact-target checks and delivery verification remain unchanged. Identical cache-eligible reads share a successful result. Snapshots remain memory-only, scoped to the tenant and auth-file generation, and bounded to 2 MiB / 128 entries. Failed reads do not populate caches.

## Project binding verification and read alias (0.6.5)

A project-name read may use its tenant-scoped, previously verified project binding for 900 seconds from `verified_at`, avoiding a repeated `GET /backend-api/pins`. Missing, invalid, future-dated or expired timestamps fail closed to a live uncached `/pins` verification. A successful live verification refreshes `verified_at` without changing the binding identity or its Library/Space references. `fresh=true` always performs live uncached verification. All mutations resolved through a named project binding continue to perform live uncached verification regardless of the binding TTL. No database schema migration is required.

For chat content, call `voice_read` once. It returns the recent visible user/assistant messages, including the latest assistant reply. `voice_response` remains available as a backward-compatible alias for existing clients; do not call it after `voice_read`. The shared broker cache remains in place for compatibility with older clients.

A known chat mutation invalidates only the affected conversation and project/general chat lists, before and after the operation, including ambiguous results. Other project and pins snapshots are retained. Creating a chat invalidates relevant project/general lists; project metadata changes invalidate relevant project snapshots. New Project creation or an unrecognized write scope conservatively invalidates the entire tenant cache.

The durable write queue admits at most 16 QUEUED/RUNNING tasks per tenant. Existing task IDs retain idempotent lookup semantics. A full queue returns `QUEUE_BACKPRESSURE` with `queued=false`, `delivered=false` and advisory retry_after_seconds=30; no new task is recorded, dispatched or automatically retried. Previously accepted tasks are not cancelled. The existing provider-wide 429 backoff and HTTP limits remain unchanged; scope is narrowed only when the provider explicitly supplies endpoint scope.

Broker deadlines include queue wait and disconnected clients are skipped before execution. Dispatch diagnostics contain only operation, pseudonymous project tag and request correlation ID; no instruction text, tokens or headers.

## Deployment and rollback

The production service is `orchestration-mcp.service`, user `orch-mcp`, loopback port 18960 behind nginx. Credentials remain outside the source tree. For a release, back up changed source and active broker/runner/gate files and take a consistent SQLite backup, stage the candidate, run isolated tests, atomically install changed modules, restart the broker and Maestro, then verify service health, OAuth discovery, authenticated MCP calls, schema and live readback. Rollback restores only changed files and restarts only the affected services; additive registry tables and existing queue/chat data are retained.

Tests: `python -m pytest -q pilot_mcp/tests tests` with the isolated development virtual environment. The production virtual environment intentionally does not need pytest. Refresh connected MCP tool schemas when the client caches an earlier tool definition. Never change RDCX, OrchVoice services or unrelated applications for a Maestro release; the shared HTTP gate change is limited to the three exact ChatGPT Project endpoints and preserves the existing limiter.
