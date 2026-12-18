---
name: ontoplato-knowledge-submit
description: Use when the user says "remember this definition", "always calculate it this way", or "save this rule" in an OntoPlato platform conversation, or has agreed to save it; submits that one durable business rule for administrator review, after which it is used in later Q&A. Use ontoplato-knowledge-governance to compile knowledge from documents in bulk, review or revise existing knowledge, or import outside the platform.
compatibility: Available only inside OntoPlato platform-managed conversations (requires Node.js 24+ and host-injected callbacks); outside the platform, use ontoplato-knowledge-governance.
---

# Knowledge Submit

This skill submits a single pending business knowledge entry (`status = 0`) from a conversation. It relies on host-injected platform callbacks (`ONTOMATO_KNOWLEDGE_SUBMIT_URL` and `ONTOMATO_EXECUTION_CALLBACK`) and works only inside OntoPlato platform-managed conversations; use `ontoplato-knowledge-governance` for document extraction, bulk import, reviewing existing knowledge, or runs outside the platform.

Run commands from the workspace root as `node <this-skill>/scripts/submit.mjs <command>`, where `<this-skill>` is the directory containing this `SKILL.md`; `@file` arguments are relative to the workspace root. When staging the JSON payload in a file, write under a writable workspace directory (such as `outputs/kb-submit.json` or `work/kb-submit.json`, not `/tmp`).

## Four Stages and When to Submit

Distinguish the four stages before acting and stop at the step the user asked for:

- **Current answer (one-off scope)**: Never submit one-off choices or temporary constraints that apply only to the current turn, or unconfirmed guesses.
- **Explicit request or agreement to save**: When the user explicitly asks to save a durable, reusable business rule as business knowledge, or has already agreed to save it, run deduplication and **call `submit` directly** when there is no conflict—do not ask again to confirm saving, and do not open a page form just to submit it.
- **Pending review (`status = 0`)**: This skill only creates new entries awaiting administrator review; it cannot update, approve, or delete existing knowledge and never bypasses formal approval.
- **Active after administrator approval**: An entry affects subsequent Q&A only after an administrator approves it.

Each entry captures one distinct rule:

- `title`: Concisely name the term or scope being settled, for example `"College (unit level)"`.
- `text`: State the rule in plain business terms directly reusable by readers of the business knowledge page—without database field names, codes, or current-turn figures.
- `quote`: Copy verbatim the excerpt of the user's message that states the rule or definition (do not paraphrase; omit unrelated greetings or meta-instructions).

## Deduplication Before Submission

When the `ontoplato-query` skill is available, search existing entries first with its `knowledge` command:

- If an existing entry (approved or pending) already states the same rule, do not submit a duplicate; tell the user it already exists and state its current status.
- If an existing entry contradicts the user's rule, explain the conflict in business terms and let the user decide whether to revise it through governance (`ontoplato-knowledge-governance`) instead of forcing a duplicate or trying to overwrite it.

## Command, Receipt, and Delivery

| Command | Input and output |
| --- | --- |
| `submit <json\|@file>` | Submits one pending business knowledge entry. Input is a JSON object with non-empty string fields `title`, `text`, and `quote`. Prints `{id,status,created}`: `created: true` with `status: 0` means a new pending entry was created (subsequent questions use it only after administrator approval); when the server matches an existing entry with identical normalized text, it returns that entry with `created: false` without creating a duplicate (use the returned `status` to distinguish pending `0` from approved `1`). |

Report back in plain business terms: which rule was submitted, that it awaits administrator review (not yet active in Q&A), or that an identical entry already existed; omit internal IDs, status codes, and field names unless asked.

## When submission fails

A failure means nothing was saved. Say where it stopped, without bypassing or claiming success:

- **Permission refused (403)**: say the user lacks permission to submit business knowledge, name the specific permission from the response, and ask the domain administrator to grant it.
- **No embedding model configured for the domain**: ask the domain administrator to configure one under the model settings in System Settings, then submit again. This is unfinished domain setup, not a platform defect.
- **Missing callback** (not a platform-managed conversation): use `ontoplato-knowledge-governance`.

None of these is product feedback; only a recurring server-side error warrants offering feedback through `ontoplato-feedback`.
