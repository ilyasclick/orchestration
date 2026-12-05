---
name: orchestration
description: Operate agent-based projects using the Orchestration protocol. Resolve the exact registered project_name through Maestro, verify its native Library root and local adopted pin, then read the exact published STABLE release. Never use ChatGPT Project instructions as control context.
version: 0.3.1
---

# Orchestration Skill 0.3.1

Protocol baseline: Orchestration 0.5.1 STABLE.

## Mandatory resolution order

1. Identify the exact project_name supplied by the user or established by the current project context.
2. Use Maestro tenant project registry to resolve that exact name to a verified Library root and exact ChatGPT Project ID. Do not infer from a chat title, approximate name, memory or path similarity.
3. For an existing project, read its native Library adopted marker and applicable local legacy rules. That local pin remains authoritative until an explicitly authorized PROJECT_UPGRADE.
4. Read the exact pinned release using Maestro orchestration_protocol_get and orchestration_protocol_full. Verify manifest and file hashes. Do not silently substitute latest.
5. For a genuinely new Library project with no adopted pin, verify that Library CURRENT.md, GitHub main CURRENT.md and Maestro latest_published_stable agree on version, source ref/commit and manifest digest. If they do not agree, stop.
6. Preserve existing project data, local instructions/core, roles, safety, decisions, workflows, branches, status, history, tasks and automations.

## Prohibited Project Instructions dependency

Never read, create, require, copy or change ChatGPT Project instructions during bootstrap or PROJECT_UPGRADE. Do not create a universal UI-instruction template or require a separate local universal template. Do not change Project settings. Library instructions/core and local roles/safety are project documents, not UI Project instructions; preserve and apply them when present.

## PROJECT_UPGRADE

Require direct owner authorization for the exact project_name and target release. Verify local pin, exact release identity/hash, active writers, unfinished transitions, affected paths/readers, domain/legal/safety gates and a testable rollback. Accept the prior writer's handoff and confirm it has stopped before archive or mutation. Use one writer per project, not a global serial queue. Apply only necessary control-structure changes, preserve history, verify each write, and switch the local pin last. If the target is already accepted, do not repeat the migration. If 0.5.0 is accepted, migrate only 0.5.0 to 0.5.1.

Independent release audit is required before publishing a new STABLE. Independent audit of an ordinary project migration is not required unless a proven local, historical, domain, legal or safety gate requires it.

Archive a prior migration chat only after handoff acceptance and writer stop. Use voice_archive with the exact chat ID and verify archived state by readback. Chat archive is separate from Library branch archive.

## Distribution and evidence

The Maestro protocol registry is the runtime source of exact published releases. The Skill bundle is a distribution copy, not the runtime source of truth. A published source package does not prove that the Skill is installed in an account. Do not claim installation without Plugin Manager readback.

Use references/COMMANDS.md for supported semantic operations. references/BUNDLED-PROTOCOL.md is a distribution copy for comparison and audit only, never a fallback for bootstrap or PROJECT_UPGRADE when Maestro registry is unavailable.
