# Install Orchestration

1. Open the supported ChatGPT Plugin Manager and select Orchestration from the authorized source. Use the published plugin ZIP for Skill v0.3.0 if the host supports importing it; otherwise use the supported update/install route. Do not invent an import mechanism.
2. Verify the installed publisher, version 0.3.0, bundled protocol 0.5.0 and source identity. If the host cannot expose verifiable installation state, report the limitation. The release asset checksums are in SHA256SUMS.txt.
3. For an existing project, keep its local adopted version. Installation does not migrate it. For a new project, follow the verified bundled STABLE and project-specific permissions.
4. Roll back through a supported Plugin Manager operation to prior verified Skill v0.2.0, preserving existing local pins. If unavailable, stop and report the blocker. Project rollback is separately authorized.

Standalone Agent Skills hosts may use their supported installer with repository `ilyasclick/orchestration`, skill `orchestration`, and published tag `v0.3.0`. Such installation does not supply ChatGPT Library capabilities.

Installation, upgrade and rollback in ordinary ChatGPT Plus have not been live-verified for this release. Owner approval waived the audit blockers; publication is not evidence of host installation.
