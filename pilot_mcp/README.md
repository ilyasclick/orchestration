# Maestro / Orchestration MCP

Endpoint: https://maestro.tdrezerv.com/mcp. Google OAuth identifies the MCP tenant, not the ChatGPT account. Bundled STABLE protocol 0.5.0; source release v0.3.0, commit 468d677b5bd9584f451544b517778732eb51e671. An existing Library project uses its verified local adoption.

## Storage

Library is canonical for existing ChatGPT projects. Default project/branch operations and all 14 protocol intents return CLIENT_ACTION_REQUIRED with a native-client workflow. The client must execute using authorized native Library tools and verify results. The MCP server has no direct Library API or delegated ChatGPT credentials; the routing result is not execution evidence. Never create SQLite duplicates or export Library data to simulate integration. If native tools are absent, report the blocker. orchestration_tool_catalog lists intents/backends; orchestration_dispatch routes any intent. Branch list supports current project context without an invented project ID.

Explicit storage=server selects independent tenant-scoped SQLite projects, branches and events. Server-only project_task_* tools require a server project ID; they do not deliver chat messages. Identity and isolation are enforced by the server.

Voice is optional; no supported delegated ChatGPT conversation transport is implemented. Voice requests fail closed; offline mock tests are not live delivery. Existing OrchVoice and RDCX are separate services.

## Deployment

Dedicated nginx host, loopback 18960, orchestration-mcp.service, user orch-mcp. Credentials at /etc/orchestration-mcp/google-client.json (root:orch-mcp 0640), never in Git. Public OAuth discovery supports S256; MCP requires authentication. OAuth and actual ChatGPT tool calls verified under owner's Google account. No second live account required for this stage per owner. Standalone MCP clients without native Library capabilities cannot perform Library operations. Refresh ChatGPT plugin tools if the schema is cached.

Tests: python -m pytest -q pilot_mcp/tests with FastMCP 4.2.4. Backup changed source files, atomic install, restart only orchestration-mcp.service, verify TLS/discovery and authenticated calls. Preserve existing database. Rollback changed source and restart only Maestro. Never change RDCX/OrchVoice.
