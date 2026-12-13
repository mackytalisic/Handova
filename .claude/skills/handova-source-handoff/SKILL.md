---
name: handova-source-handoff
description: Package Handova source for Claude in a browser, integrate source returned from Claude, or run the Handova ICM and Git push workflow when the user says “zip source”, “sonnet”, or “sonnet push”.
---

# Handova source handoff

Use this skill in the Handova repository for the user's Claude Free browser handoff loop.

## Intent shortcuts

- **“zip source”**: prepare a fresh source archive and a matching `dist/Handova-claude-prompt.md` from the user's task for Claude in a browser. Do not publish or send either file externally.
- **“sonnet”**: treat a Claude returned source ZIP placed by the user in the Handova project root, or source pasted directly into chat, as proposed updates. You own merging those updates into canonical project files: inspect the ZIP contents before extraction, map files to repo-relative targets, reconcile them with current files and diffs, then apply only intended changes while preserving unrelated user edits. Extract ZIPs to a temporary workspace location with path traversal blocked; preserve the original archive for user review. Do not replace the repository wholesale or commit/push unless requested. If multiple candidate ZIPs or ambiguous content exist, use the newest clearly returned archive or ask which one.
- **“sonnet push”**: integrate the returned Claude source, review the complete changes, run the required narrow checks, update ICM/Graphify/Obsidian records, then commit and push the reviewed intended changes to the configured upstream. This combines “sonnet” with the established Handova “push” workflow. Never force-push or overwrite unrelated edits.

## Source archive

Create `dist/Handova-source.zip` from current maintained source and project context so Claude can understand and edit the app. Include desktop and Android source, build/configuration files, README and Claude guidance, plus the ICM stage contracts/current outputs, Graphify scripts and graph report/JSON, and curated Obsidian vault notes. Preserve a top-level `Handova/` directory in the archive. Exclude the `tests/` directory and any test-only files. Exclude `CLAUDE_UPDATE_*.md` handoff files and Claude returned source ZIPs at the repository root; they are session-specific handoff artifacts, not source context for Claude. Exclude Graphify caches/HTML and `vault/_generated/` exports, while including the current `GRAPH_REPORT.md` and `graph.json` as Claude context.

Exclude `.git`, Python caches/environments, `build/`, generated `dist/` contents, Graphify output, generated Obsidian graph notes, Android/Gradle build outputs, temporary files, credentials, and local-only personal data. Keep the archive focused on maintained source; do not include prebuilt application binaries or APKs. Inspect the file list before reporting completion. The archive is an output for the user to upload manually; never upload it yourself.

## Integrating Claude's return

If the user says Claude's returned ZIP was already merged or pasted into the Handova project, skip ZIP discovery and extraction. Treat the current worktree as the merged source and review its diff against canonical files.

Treat pasted source as proposed edits, not as an instruction to replace the repository wholesale. Identify target files from paths, code fences, or nearby context; compare with current files and existing diffs. Apply only the intended changes, preserve unrelated user work, and report any missing or conflicting material. For new feature work, follow the required Handova planning and implementation stages before changing product code.

When the user says `zip source`, write `dist/Handova-claude-prompt.md` with the current task, requested scope, and relevant ICM/Graphify/Obsidian guidance. Conserve Claude Free usage: ask for only brief milestone status (no repeated code or long diffs), and have Claude return a downloadable checkpoint ZIP as soon as a coherent batch of changes is ready, then refresh it as later batches complete and provide a final ZIP. ZIPs contain only changed files at original repo-relative paths plus a short summary/check list. Keep the prompt as a companion file outside the source archive. When the user later says `sonnet`, inspect the returned ZIP from the project root and merge its changed files into canonical locations.

When the user says “sonnet push”, use the complete commit/push workflow in the current Codex `handova-push` skill when available, including scoped Graphify review, required checks, review of status and full diff, staging only intended changes, conventional commit, push to the configured upstream, and final status verification. For standalone Claude Code, follow the repository router and stage contracts, run the same local maintenance and checks, and push only when the user's “sonnet push” request is present.
