# Orchestration

Orchestration is a versioned project-state and agent-coordination protocol for ChatGPT.

Current public source package: Skill 0.3.1.
Current protocol: 0.5.1 STABLE.
Runtime exact-release authority: Maestro protocol registry.

For an existing project, resolve its exact registered project_name to a verified Library root, read its native local adopted pin, then read that exact release from Maestro. A global CURRENT pointer never changes an existing project's pin.

For a new project, Library CURRENT, GitHub main CURRENT and Maestro latest must agree on version, source ref/commit and manifest digest before bootstrap.

ChatGPT Project instructions are not part of the protocol. Bootstrap and PROJECT_UPGRADE must not read, create, require, copy or change them. Library instructions/core and local roles/safety are separate project documents and remain under local project authority.

The repository contains historical release artifacts. In particular, 0.5.0 remains immutable and its AUDIT_FAIL/owner waiver is not represented as a pass. The 0.5.1 release is self-contained and does not include the old Project Instructions template. The old packaging/manifests/repository-files.json and runtime-package.json are historical 0.4.3 artifacts; the current Skill 0.3.1 package is defined only by packaging/releases/v0.3.1/SOURCE-MANIFEST.json.

See skills/orchestration/SKILL.md and skills/orchestration/references/ for operation details. Publication of source files does not prove Skill installation in any account.
