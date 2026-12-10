---
name: ontoplato-page-operator
description: Discover OntoPlato applications and pages, read the current page projections, fill live forms, and invoke declared page operations.
compatibility: Only available inside a live OntoPlato platform page context (requires Node.js 24+ and host-injected panel callbacks).
---

# Page Operator

> This skill is only available inside a live OntoPlato platform page context (requires host-injected panel callbacks and live browser tools `present`, `observe_display`, `fill_form`, and `page_action`).

Use this skill to work with product pages through the platform's page boundary. It teaches method only. Do not assume that a page, entrance, projection, operation, or permission exists until the discovery client, generated page description, current page context, or a tool receipt supplies it.

## Discovery client

Use the bundled client from the workspace root instead of assembling curl commands (where `<this-skill>` is the directory this SKILL.md is in):

```bash
node <this-skill>/scripts/client.mjs catalog
node <this-skill>/scripts/client.mjs catalog <applicationId>
node <this-skill>/scripts/client.mjs search <query>
node <this-skill>/scripts/client.mjs description <applicationId> <entryKey> <pageKey>
node <this-skill>/scripts/client.mjs read '<read-request-json>'
```

The client reads the run callback URL, credential, and run ID from the injected environment. Never copy or print those credentials.

Discovery is permission-bound and hierarchical:

1. `catalog` with no application lists only applications the initiating user can enter.
2. `catalog <applicationId>` lists that application's admitted groups and entries.
3. `search <query>` searches admitted applications, groups, entries, and usable panel metadata. If several entrances match, ask the user to choose instead of guessing.
4. `description ...` generates the current Markdown description for one exact admitted entrance. Use it only after choosing the entrance; do not fetch descriptions speculatively for many pages.
5. `read ...` reads named projection data using the exact registered source, member path, data name, and inputs documented by the generated page description or current page context.

If `read` fails or is forbidden, say plainly that the page data could not be read and give the failure reason. Never substitute data taken from another endpoint, prior knowledge, or a guess as though it were the page's current data. If your agent has a configured data scope, a successful read includes only data inside that scope; say that the result is within your configured data scope and do not present it as the unrestricted page total.

## Current page context

When the host says which page is open, use that placement directly: application, entry, use ID, panel, canonical path, and member path are already known. Do not search merely to establish the current page. Fetch its generated description only when the task needs projection, form, recipe, or operation details that are not already present.

## Open, observe, fill, and act

Use platform tools when exposed:

- `present({ target })` opens a canonical entry path beside the conversation; `present({ target, state })` also updates declared public page state. Read the receipt and stop if the target is refused.
- `observe_display` is the sole full read-only snapshot channel, returning the live display, selections, declared public state, and complete `values` and unsaved status of all open forms.
- `fill_form` fills explicit field paths. If existing unsaved edits are reported, do not overwrite them silently.
- `page_action` invokes only operations declared in the generated page description. It uses the same permission and confirmation boundary as the signed-in user; never call the underlying write endpoint directly.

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

For a write returning `awaiting_confirmation`, do not poll or retry. Finish the round or continue independent work; the host resumes after the user answers. While waiting for confirmation, re-rendering, closing the drawer or dialog, or leaving the page and coming back does not invalidate the confirmation — clicking execute in the conversation runs the frozen version. Only when that page entry is still open and the user edits its values on the page does clicking execute in the conversation run neither version, show a platform notice asking the user to submit on the page or ask the agent to start again with the new values, and settle the confirmation. Completing the same operation on the page or choosing not to execute in the conversation also settles the confirmation. None of these platform notices wake the agent. Use the declared discard operation when the user asks to abandon unsaved edits.

Write platform links as site-relative paths beginning with `/`. Page access, panel/projection use, object/data permissions, write permissions, and confirmation remain enforced by the platform; this skill grants no extra access. If catalogue or search omits an entrance, treat it as unavailable to the initiating user.
