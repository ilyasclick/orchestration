# ChatGPT Plus workflow

Orchestration runs in ordinary ChatGPT conversations with the tools actually available in the current chat. Maestro provides registered project resolution, chat lifecycle operations and exact protocol registry access when connected.

## Library project versus ChatGPT Project

A Library project is the persistent project state and its native files. A ChatGPT Project is a UI container for chats. They are related through a verified tenant registry binding but are not the same object.

PROJECT_BOOTSTRAP initializes necessary Library control objects for an already identified project. It does not require creating a ChatGPT Project or editing Project settings. If the owner separately requests creation of a ChatGPT Project object, use the dedicated supported project-creation operation when available; that operation is separate from bootstrap.

## Project Instructions

ChatGPT Project instructions are not required for Orchestration bootstrap or PROJECT_UPGRADE. Do not read, create, require, copy or change them. Do not paste a universal instruction template into Project settings.

Library instructions/core, local roles and safety files are separate Library documents. Preserve their exact content, authority and scope. Do not mistake them for UI Project instructions or replace them with a universal template.

## Chat lifecycle

Use Maestro voice_create, voice_rename and voice_archive when those tools are available. If a required tool is unavailable, report the exact missing operation rather than claiming it was performed. Chat archive requires an accepted handoff, a stopped writer, an exact chat ID and readback. It is not the same as archiving a Library branch.

## Version and installation

Read the exact project local pin from Library and the corresponding exact STABLE from Maestro. For new projects, verify that Library CURRENT, GitHub main CURRENT and Maestro latest agree. A bundled Skill copy is not a fallback for an existing project pin. Source publication does not prove Plugin/Skill installation; verify through Plugin Manager before making an installation claim.
