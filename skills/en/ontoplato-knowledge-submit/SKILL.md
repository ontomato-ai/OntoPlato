---
name: ontoplato-knowledge-submit
description: Submit a business scope explicitly confirmed by the user in an OntoPlato conversation as pending business knowledge (status=0) for administrator approval.
compatibility: Available only inside OntoPlato platform-managed conversations (requires Node.js 24+ and host-injected callbacks); outside the platform, use ontoplato-knowledge-governance.
---

# Knowledge Submit

This skill is the single authoritative specification across OntoPlato for submitting pending business knowledge (`status = 0`).

> **Runtime boundary**: This skill relies on host-injected platform callbacks (`ONTOMATO_KNOWLEDGE_SUBMIT_URL` and `ONTOMATO_EXECUTION_CALLBACK`) and is **only available inside OntoPlato platform-managed conversations**. Outside the platform, use the `ontoplato-knowledge-governance` skill to import pending business knowledge.

Run commands from the workspace root as `node <this-skill>/scripts/submit.mjs <command>`, where `<this-skill>` is the directory containing this `SKILL.md`; `@file` arguments are relative to the workspace root. When staging the JSON payload in a file, write under a writable workspace directory (such as `outputs/kb-submit.json` or `work/kb-submit.json`, not `/tmp`).

## Admission Criteria

Submit only durable, reusable business scope that the user **explicitly agreed to save**. Never submit one-off choices that apply only to the current turn or unconfirmed guesses. Each entry captures one distinct rule:

- `title`: Concisely name the term or scope being settled, for example `"College (unit level)"`.
- `text`: State the rule in plain business terms directly reusable by readers of the business knowledge page—without database field names, codes, or current-turn figures.
- `quote`: Copy verbatim the excerpt of the user's message that states the rule or definition (do not paraphrase; omit unrelated greetings or meta-instructions).

## Deduplication Before Submission

When the `ontoplato-query` skill is available, search existing entries first with its `knowledge` command:

- If an approved entry already states the same rule, do not submit a duplicate.
- If an existing entry contradicts the user's rule, explain the conflict to the user instead of forcing submission or overwriting it.

## Command and Pending Semantics

| Command | Input and output |
| --- | --- |
| `submit <json\|@file>` | Submits one pending business knowledge entry. Input is a JSON object with non-empty string fields `title`, `text`, and `quote`. Prints `{id,status,created}`: `status` is `0` for pending administrator approval (subsequent questions use it only after approval); when the server matches an existing entry with identical normalized text, it returns that entry with `created: false` instead of creating a duplicate. |
