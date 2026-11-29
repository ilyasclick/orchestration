# Orchestration 0.5.0-rc.1 / Skill 0.3.0-rc.1

**RELEASE_CANDIDATE / NOT_READY.** This is an immutable review payload, not a published STABLE or installable production release. Existing local pins and production pointers must remain unchanged.

Candidate v003 supersedes design v002 for review only. Changes: folder-first bootstrap for new projects; legacy exact-version compatibility; explicit transition and supersession receipts; fail-closed recovery, one-writer preflight and consumer mapping; scenario-based reading routes; one normative source with reference-only adapters; historical 0.1.0–0.4.3 copies; 14 semantic operations preserved. Skill version is separate from protocol version; the last published Skill 0.2.0 is not protocol 0.2.0.

Run `python verify.py` from this directory to verify the source manifest, exact bundle blocks, references, history and selector reference model. The 19 tests do not prove live Plus installation or full behavior. The package has not been installed or promoted. An independent non-author audit of the exact frozen payload, a real disposable Plus acceptance (including upgrade/rollback and command gates), and the final owner release gate remain mandatory.

After acceptance: create a separately frozen final STABLE payload; record the exact SHA, package and checksums, publish a new tag/release with install/rollback instructions. Do not install or migrate any existing project automatically. Roll back a failed candidate by leaving current production unchanged. After any future installation, restore the prior known release through supported Plugin Manager operation, separately verify the installed version and keep local project pins unchanged unless an authorized project rollback is required.
