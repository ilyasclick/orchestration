# Orchestration commands

Commands are user intents, not a separate runtime. Execute only through tools available in the current chat and verified native Library operations.

| Intent | Meaning | Default write behavior |
|---|---|---|
| PROJECT_BOOTSTRAP | Initialize a new Library project using a verified tenant binding and exact current STABLE | Writes only necessary Library control objects; pin last |
| BRANCH_LIST | List actual branch directories and status | Read-only |
| BRANCH_CREATE | Create a scoped branch | Write after authorization |
| BRANCH_RESUME | Resume an existing branch | Read first |
| BRANCH_CLOSURE_CRITERIA | Determine whether a branch is ready to archive | Read-only |
| BRANCH_ARCHIVE | Archive an exact Library branch | Explicit request and exact path/ID |
| BRANCH_RESTORE | Restore an archived Library branch | Explicit request and exact path/ID |
| SELF_ARCHIVE_PREPARE | Prepare current chat handoff | No chat archive |
| PROJECT_UPGRADE | Migrate one registered project from its exact local pin to an explicitly authorized STABLE | One writer per project; pin last |
| VERSION_CHECK | Verify exact pin, registry version and compatibility | Read-only unless separately authorized |
| INDEPENDENT_AUDIT | Independently audit exact evidence in a separate context | Read-only |
| HANDOFF | Transfer task ownership and state | Preserve prior evidence |
| STATUS_READ | Read current status | Read-only |
| HELP | Explain available commands and tool limits | Read-only |

## Project resolution

For a registered project, resolve exact project_name through the Maestro tenant registry. Verify its Library root and exact Project ID. Existing projects use their native Library local pin; the global CURRENT pointer does not change it. For new projects, global CURRENT must match Maestro latest and the GitHub source pointer before bootstrap.

## Chat lifecycle is separate

- voice_create creates a new chat in the exact registered ChatGPT Project.
- voice_rename renames the exact chat ID.
- voice_archive archives the exact chat ID.
- Before archiving an old migration chat, accept handoff and confirm the prior writer is stopped. Verify archived state by readback.
- BRANCH_ARCHIVE moves a Library branch, not a ChatGPT chat.

## Safety

Do not read, create, require, copy or change ChatGPT Project instructions during bootstrap or PROJECT_UPGRADE. Preserve Library instructions/core and local roles/safety as separate project documents. Do not claim Plugin/Skill installation without a confirmed readback. Never repeat an uncertain send/archive/delete without exact reconciliation.
