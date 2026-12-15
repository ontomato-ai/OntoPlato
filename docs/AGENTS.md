# AGENTS — OntoPlato Documentation Guide

This file tells Agents and contributors how OntoPlato public documentation under `docs/` is organized, written, translated, and verified. For repository-wide engineering rules, PR workflow, and public repository hygiene, see root [`AGENTS.md`](../AGENTS.md) and [`CONTRIBUTING.md`](../CONTRIBUTING.md).

## 1. Directory Layout and Ownership

`docs/` is the single source of truth for OntoPlato public documentation. Do not maintain duplicate copies of user-facing docs outside this directory.

| Path | Role |
| --- | --- |
| `docs/zh/` | Chinese documentation (**authoritative source**). |
| `docs/en/` | English documentation (translated from `docs/zh/` in the same PR). |
| `docs/assets/` | Shared diagrams and media (provide light/dark SVG pairs when needed). |
| `docs/templates/` | Page templates for the four allowed page types (`concept`, `tutorial`, `how-to`, `reference`). |
| `docs/glossary.md` | Canonical Chinese ↔ English terminology table aligned with the English UI. |
| `docs/design/` | Product UI and agent interaction design standards (internal/contributor specifications, not end-user guides). |

## 2. Branching and Versioning

Documentation is versioned with code by **minor release** (not per patch):

- `develop` holds documentation for the next unreleased version.
- `release/<major>.<minor>` holds documentation for that minor release line; release tags (`v<major>.<minor>.<patch>`) snapshot the exact docs for that release.
- **Change direction**:
  - Changes that apply only to the next version go to `develop`.
  - Fixes or release notes that belong in a released minor go directly to `release/<major>.<minor>`, then merge back to `develop` via a merge commit. Do not cherry-pick in the opposite direction.
- Never store copied snapshots of older versions inside any branch.
- For small behavioral differences between versions, note them inline (for example, "Since 5.1" / "5.1 起") instead of creating a separate page.

## 3. Information Architecture (Product Areas)

Organize user-facing pages under `docs/zh/` and `docs/en/` by product area:

1. **Get started** — first-run verification (`quickstart.md`).
2. **Concepts & architecture** — mental models, service layering, security and data boundaries (`architecture.md`).
3. **Capability guides** — modeling, querying, metrics, actions, workflows, triggers, identity & access, apps, agents, object views (`capabilities/`).
4. **Deploy & operate** — installation, configuration, operations, upgrades, builds, local development (`deployment/`).
5. **Extend** — data adapter plugins, identity plugins, skills, app SDK (`identity-plugins/`, `capabilities/data-adapter-plugins.md`, `skills/`).
6. **Reference** — HTTP/MCP interface entrypoints, OpenAPI links, configuration reference (`reference/`, `deployment/configuration.md`).
7. **Release notes** — one page per minor release (`release-notes/<major>.<minor>.md`).

Keep file paths and anchor slugs stable. Do not move or rename an existing page: the READMEs, other pages, and readers outside the repository link to these paths.

## 4. One Page, One Type

Every user-facing page must serve **one primary purpose** and follow the matching template in [`docs/templates/`](templates/README.md):

- **Concept (`templates/concept.md`)**: Explains what something is, how it works, and its boundaries. Do not embed full installation runbooks or parameter reference tables.
- **Tutorial (`templates/tutorial.md`)**: Guided, end-to-end walkthrough from zero to one verified outcome. Pick one working path; link out for alternatives.
- **How-to (`templates/how-to.md`)**: Goal-oriented procedure for a specific operational or administrative task. State prerequisites, numbered steps in text, verification, and rollback.
- **Reference (`templates/reference.md`)**: Neutral, scannable specification (config keys, endpoints, SPI contracts, status codes). Do not mix tutorials or long conceptual prose.

When an existing page mixes multiple types, follow the current layout for incremental edits unless splitting that page is explicitly in scope for your task.

## 5. Language, Translation, and Structural Parity

- **Chinese is the source**: Write or update `docs/zh/` first.
- **Translate in the same PR**: Update the paired `docs/en/` file in the same pull request. An Agent may produce the English translation, and a human reviewer must verify it before merge.
- **Enforce 1:1 structural parity**: Every file under `docs/zh/` must have an exact counterpart at the same relative path under `docs/en/`. Match:
  - heading count and heading levels (`#`, `##`, `###`, ...);
  - code blocks (count and language tags);
  - tables (count, column count, and row count);
  - links (same target paths and external URLs, using language-appropriate anchors).
- **Use exact English UI terminology**: Every UI label, menu path, page title, and button name in `docs/en/` must match the actual English interface string recorded in [`docs/glossary.md`](glossary.md). If a term is not yet in the glossary:
  1. Look up its exact English string in the product locale sources (`packages/data-engine-core/conf-defaults/lang/en.json`, `packages/data-engine-core/src/main/resources/applications/*.json`, `packages/workbench-server/src/i18n/locales/en.ts`, `packages/platform-core/src/locales/base/en.ts`, `packages/platform-core/src/locales/base/platform-schedules-en.ts`, `packages/platform-core/src/ontology-i18n/locales/en.ts`, `packages/platform-admin/src/locales/en.ts`, `packages/builtin-panels/*/*/panel.json`).
  2. Add the verified pair to [`docs/glossary.md`](glossary.md) in the same PR.
  3. Only invent a `Docs convention` term when the UI has no corresponding label, and document it in `docs/glossary.md`.

## 6. Agent-Friendly Writing Rules

OntoPlato documentation is consumed directly by AI Agents (as raw `.md` files and through RAG/search) as well as human operators. Follow every rule below:

1. **Lead with the answer**: Open every page with one sentence stating who the page is for, what it does, or the core conclusion. Open major sections with a direct summary sentence before diving into details.
2. **Make every section self-contained**: An Agent may retrieve a single H2/H3 section in isolation. Repeat the critical precondition, target file, service name, or role inside the section instead of writing "as noted above" or assuming linear reading.
3. **Write all instructions in text, never screenshots alone**: Spell out exact navigation paths (`**System settings → Models → Model usage**`), button labels, form fields, CLI commands, and expected outputs in plain text. Images and diagrams may supplement text, never replace it.
4. **Use explicit literals and identifiers**: Put exact environment variables, file paths, endpoints, error codes, and status strings in backticks (for example, `ONTOMATO_AUTH_SALT`, `POST /api/assistant`, `422`, `READY`). Avoid ambiguous pronouns ("it", "this option", "that page").
5. **Preserve stable URLs and explicit headings**: Use descriptive headings that reflect the section's subject. Avoid changing existing filenames or heading anchors casually.
6. **Document only shipped behavior**: State only what the target version actually does. Write preconditions, permission requirements, and known limits explicitly. Never describe planned, experimental, or unfinished behavior as already supported.
7. **Keep code examples copy-pasteable and sanitized**: Use RFC 5737 / RFC 2606 placeholders (`192.0.2.10`, `127.0.0.1`, `example.com`) and dummy secrets (`change-me`). Never include internal IPs, internal domains, private registries, file-share/NAS paths, customer names, or real credentials.

## 7. Release Notes

- Maintain one file per minor release at `docs/zh/release-notes/<major>.<minor>.md` and `docs/en/release-notes/<major>.<minor>.md`.
- Add one `## <major>.<minor>.<patch>` section per patch release (newest first within the minor page).
- **Required subsection**: Every patch section must include `### 升级与不兼容改动` / `### Upgrade and Incompatible Changes`, stating whether migration is required, what changed incompatibly, and how to handle it. Write `无。` / `None.` if there are no upgrade or incompatible changes.
- **Drafting workflow**: Generate a starting draft between tags with:

  ```bash
  node scripts/generate-release-notes.mjs --from <previous-tag> --to <new-tag> --lang zh
  node scripts/generate-release-notes.mjs --from <previous-tag> --to <new-tag> --lang en
  ```

  Rewrite raw commit lines into clear, reader-facing release notes before committing. Reuse the same text for the GitHub Release.

## 8. Pre-PR Checklist for Agents

Before opening a pull request that touches `docs/`:

- [ ] Changed behavior, config, APIs, plugin contracts, or deployment files? Updated both `docs/zh/` and `docs/en/` in the same PR.
- [ ] New page? Used the right template from `docs/templates/` and deleted all `<!-- ... -->` template comments.
- [ ] Structural parity? Paired `docs/zh/` and `docs/en/` files have matching headings, tables, code blocks, and links.
- [ ] Terminology? Every English UI label matches [`docs/glossary.md`](glossary.md) and the product's English locale files.
- [ ] Links? All relative Markdown links and anchors resolve to existing files and headings.
- [ ] Public hygiene? Zero internal IPs, internal domains, NAS paths, customer names, real credentials, or pure Apache 2.0 license misstatements.
- [ ] Requirement ledger? The task has a record in the team ledger with its status, progress and note updated for this change (see root [`AGENTS.md`](../AGENTS.md#requirement-ledger-task-bookkeeping)).
