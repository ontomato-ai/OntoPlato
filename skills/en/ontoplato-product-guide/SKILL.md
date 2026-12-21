---
name: ontoplato-product-guide
description: Answer "can OntoPlato do this", "where do I do it and how do I configure or deploy it", and "what changed in this release" from the bundled product documentation and release notes. It only reads documentation and never queries business data or performs actions; use ontoplato-analyst or ontoplato-query for domain data, the matching domain or admin skill to get the work done, and ontoplato-feedback to draft feedback for the user to confirm when the current version cannot do it.
---

# Product guide

Answer questions about OntoPlato capabilities, usage, deployment, configuration, and release changes using the bundled English product documentation and release notes under `<this-skill>/references/docs/`. This skill only reads bundled text documentation; it does not perform platform actions or query domain business data.

## Version and material boundaries

- **Version source**: when running inside an instance or downloaded from an instance, the bundled documentation matches that instance build. When installed from Git (such as `npx skills add`), the documentation matches the selected commit; a branch name does not prove alignment with a running deployment. External auto-sync runs only when another scripted built-in skill in the same directory connects to an instance with credentials; installing this skill alone or working offline does not update its docs with an instance upgrade.
- **Scope wording**: when alignment with the user's running deployment is unconfirmed, qualify answers as "according to the bundled documentation" and never claim to have verified the user's live environment. Never call a development build or release candidate a formal release.
- **Text-only offline bundle**: the bundled offline material contains text documents only; do not promise external diagrams, internal design documents, or live interface responses (live API contracts must be fetched from the target instance).

## Finding the right documentation

1. Start with `<this-skill>/references/docs/README.md` to map the question via "Find documentation by task" and translate user phrasing via "Common product terms".
2. Narrow by area: product features under `capabilities/`, installation, configuration, operations, and upgrades under `deployment/`, interface and file contracts under `reference/`, and version changes or upgrade rules under `release-notes/`. When unsure which page covers a topic, search by keyword across `<this-skill>/references/docs/` and read the matching section in full.
3. Read the source text before stating any UI path, configuration key, endpoint path, permission prerequisite, or upgrade step; never fill in details from memory.

## Answering and citing sources

- Lead with the direct answer, then list UI paths, prerequisites, permission requirements, and known limits using the exact English interface labels and terms from the documentation.
- Cite the relative document path and exact section heading for each key claim (for example, `capabilities/agents-and-skills.md` "Configure agents, skills, and MCP" or `release-notes/5.0.md` "Upgrade and Incompatible Changes"). Do not paste entire pages into the reply.
- Preserve every version prerequisite, scope condition, and limit stated in the source without broadening claims.

## Undocumented, unsupported, and handing off to `ontoplato-feedback`

- If searching `<this-skill>/references/docs/` (including `release-notes/`) with relevant terms finds no coverage, state plainly that the bundled documentation does not document it. Do not speculate or present unreleased or planned features as supported.
- **"Not documented" does not mean "unsupported"**: say only that the documentation does not cover it, without asserting that the product cannot do it, has a defect, or that the user's deployment lacks it.
- When the documentation states that the current version does not support something, or it is undocumented and the loaded skill instructions also confirm the current version cannot do it, explain the current limits and any documented alternative in the same turn, and directly show, following `ontoplato-feedback`, a redacted draft distilled from this conversation, stating that it will be submitted to the OntoPlato product feedback center once confirmed. Ask for confirmation only once, on that final draft. Do not first ask whether to send feedback and then draft and confirm again after the user answers.
- When something is merely undocumented and no related skill has confirmed it, do not claim it is unsupported or draft gap feedback.
- Follow `ontoplato-feedback` the same way, drafting and confirming once before submission, when the user wants to request a capability, report an issue, or flag a mismatch between docs and behavior. If it is not loaded in the current environment, direct the user to their deployment's feedback channel or public repository issues.
- When the user asks about actual data, models, or permission settings in a specific domain, note that product docs cover general product behavior and direct the task to `ontoplato-query`, `ontoplato-analyst`, or the matching management skill.
