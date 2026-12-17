# Commands

Every command runs as `node <this-skill>/scripts/governance.mjs <command> [<json|@file>]`, takes a single JSON object (inline JSON or `@file`), and prints JSON.

| Command | Arguments |
| --- | --- |
| `begin` | Optional `message` (default `"Govern knowledge through standard skills"`) and `id` (to resume an existing governance record); opens or resumes an external governance window outside the platform (in platform runs the host manages windows automatically—do not switch to external `begin`) |
| `close` | `{}`; closes the external governance window (external runs only; fails in platform runs) |
| `read-input` | `{}`; reads and registers the current user's original message as an extraction source |
| `import-knowledge` | `items`: array of `{id, title, text, sourceIds, tags?}`. In platform runs (for revising existing entries or when the user asks to inspect/edit in a live form), queries existing business knowledge and returns live-form payloads (`items[].page`, `mode`, `form`, and `id` for updates) without writing directly; outside the platform, directly imports new pending records with stable IDs through the external window |
| `import-pending` | Same input as `import-knowledge`. Submit new pending entries through the current governance window in hosted and external runs. |
| `read-knowledge` | `query?`, `id?`, `index?`, `offset?`, `maxChars?` (1000–20000); start with `{}` |
| `read-ontology` | Same pagination arguments as `read-knowledge` |
| `search-history` | `query?`, `agentId?`, `from?`, `to?`, `offset?`, `limit?` (1–100); start with `{}` |
| `read-history` | `hostId`, `runId`, `offset?`, `maxChars?` (1000–20000) |
| `read-evidence` | `hostId`, `runId`, `artifactId?`, `offset?`, `maxChars?`; reads runtime messages and artifacts |
| `collect-turn-artifacts` | Same arguments as `read-evidence`; reads existing runtime messages and artifacts only, never collects logs |
| `read-work-record` | Same pagination arguments as `read-knowledge` |
| `update-work-record` | Optional `summary`, `notes`, `reviewedKnowledgeIds`, `issues` |

## Source Registration and Issue Fields

- Source registration accompanies the corresponding read commands automatically; never substitute a filename or display label for a host-returned source ID.
- Each item in `issues` retains `id`, `title`, `category` (`ontology`/`knowledge`/`data`), `status` (`proposed`/`pending`/`confirmed`), `problem`, `before`, `after`, `basis`, and `sourceIds`.
- Unknown request fields are rejected; read the endpoint error and fix arguments rather than ignoring a failed call.

## History Search Notes

- `search-history` returns records and `nextOffset`. Time bounds are ISO timestamps with `from` inclusive and `to` exclusive; each record supplies `hostId` and `runId` for subsequent `read-history`/`read-evidence` calls.
- Only user questions, final answers, and artifacts are returned; feedback, decisions, and quality annotations are not returned.
- A `null` `agentId` indicates that an older run did not record its agent identity.

## Pending Import Receipts and Callbacks

In a platform-hosted run, after registering sources, run directly:

```sh
node <this-skill>/scripts/governance.mjs import-pending @work/arguments.json
```

The script resolves the active window's record and run IDs from `$ONTOMATO_GOVERNANCE_WINDOW_URL` and posts to `$ONTOMATO_ONTOLOGY_URL/ontology/ai/knowledge-governance/<recordId>/runs/<runId>/actions/import_knowledge`. Both requests send `X-Ontomato-Callback-Credential: $ONTOMATO_EXECUTION_CALLBACK`, while the session bridge supplies active run and session headers.

For both `import-pending` and external `import-knowledge`, the server receipt lists newly written pending IDs in `imported` and existing IDs with identical title and text in `skipped`:

- `status: "pending"` is present only when `imported` is non-empty and applies solely to IDs in `imported`;
- skipped entries retain their existing state, and the receipt implies no approval status for them;
- reusing an existing ID with a different title or text is refused.

For the live page form workflow, see [extraction](extraction.md).
