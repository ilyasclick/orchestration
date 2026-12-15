# Production provenance and reconciliation

## Active execution paths observed

| Component | Active path | Observed identity |
|---|---|---|
| MCP application | `/opt/orchestration-mcp/source/pilot_mcp/server.py` | `orchestration-mcp.service`, Python module `pilot_mcp.server`, working directory `/opt/orchestration-mcp/source` |
| HTTP broker | `/usr/local/sbin/maestro-voice-broker.py` | `maestro-voice-broker.service`, root-owned process |
| HTTP runner | `/usr/local/libexec/maestro-voice-runner.py` | launched by broker; broker constant `RUNNER` points to this exact path |
| Runner support | `/var/lib/orch-voice/tools/` | `PYTHONPATH` supplied by broker; includes `voice_http_transport.py`, `voice_library_files.py` and the preserved helper set in `files/runtime-tools/` |

The broker is a long-running process. The runner is a per-request subprocess, not a persistent systemd service.

## Versions and hashes

- Live MCP source declares `APP_VERSION="0.6.4"` and `DEPLOYMENT_RELEASE="MAESTRO_0_6_4_LIBRARY_FILE_TRANSPORT"`.
- The live source broker hash is `31f6c366c0b6dfb4104f65cb6a50e4916d71d70677a631e59a4046e30cfe6d3a`, exactly matching the broker file in the 0.6.3 release manifest.
- The 0.6.3 manifest's `server.py` hash is `d7ac445165e12c7145885b53bb90a80323306b8d7c2b3b58170e0b6a98c8fcb1`; current live `server.py` is `e3c1ffb1fa3e85339220214a6e6c0bed183935563568c6d12147d371a39f9c06` and contains the 0.6.4 file-transport tools.
- The source runner is `df2765559f0cdea65176e7eee0a41c45379dc45b5c78a0073353c42121505d13`; active production runner is `04cb4eada9a78739159d4b6b147502b43f80ff8c016ac187d3f08ca39a920937`.
- Active production broker is `5eeb8f9070d6a1705efec8e9ce5ea275efbb8b03deacb46df6fe133a18adc1ad`.
- Active `voice_library_files.py` is `c05c58f42f54d9fc359026df017800204968308d689d32be505173b5ded21300`.

Exact per-file source and runtime hashes are recorded in `BASELINE-MANIFEST.json`.

## Exact code delta

The production broker adds the explicit operations `file_roots`, `library_download` and `library_upload`; includes the two library transfer operations in write/cache invalidation handling; and keeps `library_download` from clearing unrelated read snapshots. The production runner adds three corresponding handlers, importing `voice_library_files` for these operations. The source copies in `/opt/orchestration-mcp/source/pilot_mcp/deploy/` do not contain these additions.

The separate runtime module `voice_library_files.py` was created at 2026-12-08 23:38:26 UTC. The active runner was modified at 23:38:40 UTC and active broker at 23:44:20 UTC. The MCP source `server.py` was modified at 23:43:35 UTC. The service journal records the MCP restart at 23:43:46 UTC, broker restart at 23:44:23 UTC, and first `file_roots` dispatch at 23:46:48 UTC. These timestamps and the exact diffs are consistent with a partial 0.6.4 file-transport rollout.

The existing 0.6.3 deployment script installs the broker but does not install the runner. The active broker and runner were therefore updated outside the checked-in 0.6.3 deployment package or by a separate unrecorded step.

## Provenance limitations

- No `.git` directory or Git `HEAD` was found under the inspected `/opt/orchestration-mcp` tree or its inspected backup subtree. `git rev-parse` from the source root returns `fatal: not a git repository`.
- There is no `/opt/orchestration-mcp/releases/0.6.4` release directory or 0.6.4 manifest. The available 0.6.3 manifest confirms the source broker, not the later production broker/runner delta.
- The inspected auth/system logs and RDCX audit records did not identify a source commit, installer command or author for the 0.6.4 delta.

Therefore the exact deployed bytes, active paths, file-level changes and approximate rollout time are established; the original author, commit and deployment artifact are not recoverable from the inspected evidence. This candidate does not invent that missing provenance. It snapshots the exact active production broker, runner and required runtime helpers, then makes the source and production broker/runner copies converge in the 0.6.5 package.

## Safety boundary

All candidate code and release artifacts are under `/opt/orchestration-mcp/releases/0.6.5-rc1/`. Production source, active broker, active runner and runtime helper files were not modified; neither service was restarted, and no live ChatGPT HTTP operation was run for benchmarking.

A test-isolation defect was found during the first full-suite run: `test_protocol_registry` used the module's default Store and inserted one synthetic `users` row for the test principal `test@example.test`. The row had no project bindings, voice settings, tasks, receipts or other tenant state. The exact synthetic row was deleted after verifying those related tables were empty. The affected tests now explicitly use temporary Stores, and `run-tests.sh` sets a temporary `PILOT_DB` for the entire suite. The final 66-test run passed using that isolated harness. No project, chat, queue or receipt data was modified by the tests.


Rollout-script correction during owner-authorized deployment:
- The first deploy attempt stopped before replacing application files because systemd reports `TasksCurrent=[not set]` and an empty `ControlGroup` for a stopped unit, not numeric zero. The automatic deployment trap restarted both services from the unchanged 0.6.4 baseline.
- The first explicit rollback attempt encountered the same invalid check; its error trap restarted MCP. File hashes remained at the original 0.6.4 baseline.
- `deploy.sh` and `rollback.sh` now verify `ActiveState=inactive` plus an empty `ControlGroup` after `systemctl stop`, and no longer compare a stopped unit's unset `TasksCurrent` with zero. The rollback error trap is armed before stopping MCP. No application payload, broker, runner, runtime helper, protocol, database schema or authorization behavior changed in this correction.
