# Distribution

Skill source version: 0.3.1.
Protocol bundle version: 0.5.1 STABLE.
Protocol release is self-contained and does not include a Project Instructions template.

The exact public source identity is read from Orchestration protocol CURRENT.md: source ref, source commit and manifest SHA-256. The release ref is a locator; the commit hash is the immutable source identity. Do not infer an installed version from the repository branch or source publication.

The Maestro protocol registry is the runtime authority for exact published protocol bytes. GitHub source files and the native Library release folder must match its manifest and SHA-256 values. The Skill bundle is a distribution copy and must not override a project's local adopted pin.

Legacy packaging/manifests/repository-files.json and runtime-package.json are historical 0.4.3 artifacts and are not build inputs for Skill 0.3.1. The current package allowlist is packaging/releases/v0.3.1/SOURCE-MANIFEST.json.

Plugin Manager installation is a separate account operation. Report PLUGIN_INSTALLED only after a successful installation readback. Do not claim installation from a public commit, branch, zip or documentation page.
