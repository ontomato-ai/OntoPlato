---
name: ontoplato-page-operator
description: Inside an OntoPlato platform page, find and open the application or page the user wants, read the data, lists, and forms on the current page, fill the form on screen, and run page operations such as save or submit. Use when the user says "open this page", "what does this page show", "fill in this form for me", or "click save/submit for me"; when the user's intent is clear and a dedicated skill can do the work directly, use that skill instead of forcing page navigation.
compatibility: Only available inside a live OntoPlato platform page context (requires Node.js 24+ and host-injected panel callbacks).
---

# Page Operator

> This skill is only available inside a live OntoPlato platform page context (requires host-injected panel callbacks and live browser tools `present`, `observe_display`, `fill_form`, and `page_action`).

## When to Use Page Operations vs Direct Tools

- **Prefer authorized direct tools when available**: If a dedicated skill provides an official authorized command or tool that can complete the user's clear request directly, use that tool—**do not navigate to a page, fill a form just to wait for manual submission, or ask again verbally**; not having a page open is not a reason to refuse.
- **When to use this skill**: Use this skill through the platform's page boundary when the user wants to open or switch product pages, read the data on the current page (called projections in page descriptions), inspect or edit the form currently on screen or its unsaved draft, preview page state, or invoke an operation only exposed through the current page's declarations.
- **Stop at the step the user asked for**: Stay read-only when inspecting a page or data; stop at `fill_form` without saving when the user only wants to review a draft; when the user has explicitly asked to save or run an action, invoke the declared `page_action` directly after filling—**do not ask again verbally before invoking it**, and let the platform apply its active confirmation mode.
- **Check the tools available this turn.** Page descriptions list supported operations, but invoking one also requires the corresponding tool. The discovery client only locates and reads pages. If neither a dedicated write tool nor the matching page tool is available, report what you could read and what remains unsaved. Do not guess callback routes, try undeclared endpoints or infer that the user lacks permission.

## Discovery client

Use the bundled client from the workspace root instead of assembling curl commands (where `<this-skill>` is the directory this SKILL.md is in):

```bash
node <this-skill>/scripts/client.mjs catalog
node <this-skill>/scripts/client.mjs catalog <applicationId>
node <this-skill>/scripts/client.mjs search <query>
node <this-skill>/scripts/client.mjs description <applicationId> <entryKey> <pageKey>
node <this-skill>/scripts/client.mjs read '<read-request-json>'
node <this-skill>/scripts/client.mjs read @work/request.json
```

The client reads the run callback URL, credential, and run ID from the injected environment. Never copy or print those credentials.

Discovery is permission-bound and hierarchical:

1. `catalog` with no application lists only applications the initiating user can enter.
2. `catalog <applicationId>` lists that application's admitted groups and entries.
3. `search <query>` searches admitted applications, groups, entries, and usable panel metadata. If several entrances match and the current application, page context, and user goal do not distinguish them, ask the user to choose instead of guessing.
4. `description ...` generates the current Markdown description for one exact admitted entrance. Use it only after choosing the entrance; do not fetch descriptions speculatively for many pages.
5. `read ...` reads named projection data using the exact registered source, member path, data name, and inputs documented by the generated page description or current page context.

If `read` fails or is forbidden, say plainly that the page data could not be read and give the failure reason. Never substitute data taken from another endpoint, prior knowledge, or a guess as though it were the page's current data. If your agent has a configured data scope, a successful read includes only data inside that scope; say that the result is within your configured data scope and do not present it as the unrestricted page total.

## Current page context

When the host says which page is open, use that placement directly: application, entry, use ID, panel, canonical path, and member path are already known. Do not search merely to establish the current page. Fetch its generated description only when the task needs projection, form, recipe, or operation details that are not already present.

## Open, observe, fill, and act

Use platform tools when exposed:

- `present({ target })` opens a canonical entry path beside the conversation; `present({ target, state })` also updates declared public page state. Read the receipt and stop if the target is refused.
- `observe_display` is the sole full read-only snapshot channel, returning the live display, selections, declared public state, and complete `values` and unsaved status of all open forms.
- `fill_form` fills explicit field paths. When target fields already have unsaved edits made by the user, the tool refuses without overwriting (`not_filled` / `blocked_unsaved`)—ask the user first and pass `overwriteUnsaved: true` only after explicit confirmation. Changing a field configured to save on blur or change triggers its registered save operation (returning `awaiting_confirmation` or `executed` according to the session mode).
- `page_action` invokes only operations declared in the generated page description (fill form fields with `fill_form` first; never pass form field values to `page_action`). It uses the same permission and confirmation boundary as the signed-in user; when working through a page, never call underlying write endpoints directly to bypass that boundary. When multiple page calls are emitted in the same turn, if an earlier step fails or returns `awaiting_confirmation`, `reobserveRequired`, or `unknown`, later calls in the batch are skipped (`previous_step_failed`).

### Compact receipts and when to re-observe

`present`, `fill_form`, and `page_action` return **compact receipts** containing only the step outcome and what changed in this step, instead of repeating full form `values`:

- Fields requested by `fill_form` that landed verbatim are listed in `filledFields` without echoing their values; only fields normalized or defaulted by the form/owner, or mutated by linkage/conditional branches, appear in `changedFields`, `removedFields` (removed keys, distinct from values cleared to `null` or `""`), or `truncatedFields`.
- Secret field values are never returned; presence changes appear only as paths in `changedSecretFields`.
- Forms newly opened or target-switched in the step carry `valuesOmitted: true` (keeping metadata such as `member`, `target`, `dirty`, and `dirtyFields`).
- When a single changed field serializes beyond 512 characters, or a form's combined `changedFields` exceeds 2048 characters, that field moves to `truncatedFields` as `{ path, type, size, preview }` (`preview` is a 120-character prefix, never the full value).
- **When you must call `observe_display`**: whenever you need full form contents, initial/reloaded values of a `valuesOmitted: true` form, the full text of a `truncatedFields` entry, when you are unsure of the current form state, or whenever a receipt returns `reobserveRequired: true` (with `drift`) or `reason: "stale"` — call `observe_display` first to inspect the live page and realign before acting again.

Minimal example (editing a nested field `/function/name` that triggers linkage and a truncated large field):

```json
// Excerpt from fill_form({ values: { "/function/name": "calc_revenue" } }) receipt
{
  "status": "filled",
  "reason": "form_updated",
  "member": "form",
  "filledFields": ["/function/name"],
  "current": {
    "known": true,
    "target": {
      "kind": "page",
      "url": "/ontology/metric-views/new",
      "forms": [
        {
          "member": "form",
          "dirty": true,
          "dirtyFields": ["/function/name", "/function/returnType", "/function/files"],
          "changedFields": { "/function/returnType": "table" },
          "truncatedFields": [
            { "path": "/function/files", "type": "object", "size": 1480, "preview": "{\"main.py\":\"def calc_revenue..." }
          ]
        }
      ]
    }
  }
}
```

In this example, `/function/name` landed verbatim so it appears only in `filledFields`; the linked `/function/returnType` update appears in `changedFields`; the oversized `/function/files` object moves to `truncatedFields`. Call `observe_display()` whenever you need the full value from `forms[].values`.

## Platform Confirmation Modes, Pending Confirmation, and Actual Completion

The platform handles page writes under the session's active confirmation mode; base your reply strictly on the receipt:

- **Default confirmation mode**: Business writes (as well as discarding dirty form edits and auto-save field changes) return `status: "awaiting_confirmation"` and ask the user to confirm in the conversation.
- **Full-auto session mode**: Writes execute immediately after verifying that live page state is unchanged and return `status: "executed"`.
- **Distinguish unsaved, awaiting confirmation, executed, and unknown**:
  - `status: "filled"` only means fields were filled into the live form and are **still unsaved** (unless an auto-save field returned `executed`); never report it as saved.
  - `status: "awaiting_confirmation"` means the write has **not executed yet** and is waiting for the user's confirmation in the conversation; never report it as completed, and do not poll or retry—finish the round or continue independent work so the host resumes after the user answers.
  - Only `status: "executed"` confirms that the page operation actually ran (still check the receipt for `partially_executed`, skipped items, or rejections).
  - If a receipt returns `status: "unknown"` (missing outcome), do not blindly retry the write; check the returned `intentId` or call `observe_display` to inspect live page state first.

While waiting for confirmation, re-rendering, closing the drawer or dialog, or leaving the page and coming back does not invalidate the confirmation — clicking execute in the conversation runs the frozen version. Only when that page entry is still open and the user edits its values on the page does clicking execute in the conversation run neither version, show a platform notice asking the user to submit on the page or ask the agent to start again with the new values, and settle the confirmation. Completing the same operation on the page or choosing not to execute in the conversation also settles the confirmation. None of these platform notices wake the agent. Use the declared discard operation when the user asks to abandon unsaved edits.

Write platform links as site-relative paths beginning with `/`. Page access, panel/projection use, object/data permissions, write permissions, and confirmation remain enforced by the platform; this skill grants no extra access. If catalogue or search omits an entrance, treat it as unavailable to the initiating user. Report back in plain business terms what was opened, filled, still unsaved, awaiting confirmation, executed, or refused, without repeating field paths, use IDs, member paths, or receipt status codes.

## When it cannot be done

- **Refused (403)**: state how far it got and which step was refused. For missing edit access to the object behind the page (`OBJECT_FORBIDDEN` for edit, or `PRIVATE_DRAFT`), ask its author or a co-author to add the user as a co-author; for an inaccessible application entry, an unusable panel or object, a missing management operation, or hidden data, ask the domain administrator. Name the specific permission from the response, never guess, and never reveal pages, objects, or fields hidden by the missing access.
- **The page lacks what the user needs**: use `ontoplato-panel-builder` to create or change panels and pages, `ontoplato-app-builder` to build an application, and `ontoplato-model-builder` for missing data or business models. When the platform truly cannot do it, offer feedback through `ontoplato-feedback`; a missing page tool in this turn or a pending confirmation is not a platform gap.
