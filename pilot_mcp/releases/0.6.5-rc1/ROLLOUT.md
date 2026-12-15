# Rollout plan — owner approval required

This package is not deployed. Do not execute `deploy.sh` until the owner separately and explicitly approves production deployment. The script additionally requires `MAESTRO_065_OWNER_APPROVED=YES` and a non-empty `MAESTRO_065_OWNER_APPROVAL_REF`.

1. Verify package integrity: from this directory run `sha256sum -c SHA256SUMS`; run `./run-tests.sh` to execute the full suite against a temporary database.
2. Review `PROVENANCE.md`, `BASELINE-MANIFEST.json`, `MANIFEST.json`, `PATCH.diff` and `PRODUCTION-RECONCILIATION.diff`.
3. Confirm the live baseline still matches the exact SHA-256 values embedded in `deploy.sh`. The script aborts on any drift, including broker, runner or runtime helper changes.
4. Confirm both services are active and the durable voice queue has no `QUEUED` or `RUNNING` tasks, no `RUNNING` groups and no `live_worker` process. The script checks before and after stopping MCP and waits for `ActiveState=inactive` and an empty systemd `ControlGroup` after stop (stopped units report `TasksCurrent=[not set]`, not zero). The observed snapshot had 0 queued/running tasks, 0 running groups, 0 live workers, 6 stale `START_ARMED` groups whose tasks are all `CANCELLED_BY_OWNER`, and 25 terminal `NEEDS_RECONCILIATION` tasks.
5. After separate owner approval only, run `MAESTRO_065_OWNER_APPROVED=YES MAESTRO_065_OWNER_APPROVAL_REF='<owner approval reference>' ./deploy.sh` as an authorized administrator.
6. The script creates a timestamped backup under `/var/backups/orchestration-mcp/`, stops MCP, drains broker subprocesses, installs the unified source/production broker and runner, starts broker then MCP, and verifies paths, hashes, socket and listener.
7. After deployment, verify `orchestration_health`, `orchestration_version` (service `0.6.5`, deployment marker `MAESTRO_0_6_5_PROJECT_BINDING_TTL_AND_READ_ALIAS`), and tool catalog presence of both `voice_read` and `voice_response`.
8. Read-only smoke checks: a bound project read within TTL should not dispatch `projects`; `fresh=true` should dispatch one live `projects` check; a named write preflight must still dispatch live `projects`. Do not send messages or mutate projects as part of smoke testing.
9. Confirm the file-transfer tools still exist and the runtime dependency hashes remain unchanged.
10. Record the deployment result and backup path. If any post-deploy check fails, stop new use and follow `ROLLBACK.md`.

The deploy script contains an automatic restore path for errors after the backup is complete. It does not change protocol pins, database schema or runtime helper files.
