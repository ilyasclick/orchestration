# Maestro 0.6.5 — verified project binding TTL and single-read guidance

## Included

- Reconciles the broker and runner source copies with the exact 0.6.4 production versions, preserving Library file transfer operations and their runtime helpers.
- Adds a 900-second tenant-scoped verified-project-binding TTL based on the existing `project_bindings.verified_at` column.
- Project-name read operations may reuse a binding only while its timestamp is valid and younger than 900 seconds.
- Expired, missing, invalid or future-dated timestamps fail closed to a live, uncached `GET /backend-api/pins`. A successful live check refreshes only `verified_at` and `updated`.
- `fresh=true` always bypasses the binding TTL and broker cache for project identity verification.
- Named-project mutation paths continue to perform live, uncached project identity verification, even when the binding timestamp is fresh.
- Documents `voice_response` as a backward-compatible alias. New callers should use `voice_read` once; both tools remain available.
- Updates the MCP server instructions, tool descriptions, help output and README.

## Compatibility and data

- No tool is removed or renamed.
- No database schema migration; the existing `verified_at` field is reused.
- Existing binding IDs, project IDs, Library roots, Space IDs and verification references are preserved.
- Existing broker read-cache semantics and Library file-transfer operations are preserved.
- No protocol STABLE release, project-local pin, queue state or user data is changed.

## Explicit exclusions

The limited chat-list pagination optimization and the authorization-status cache are not included. No change is made to `READ_TTL` values or the `voice_status` path.

## Deployment state

Release candidate only. Production deployment has not been performed and requires a separate explicit owner approval.
