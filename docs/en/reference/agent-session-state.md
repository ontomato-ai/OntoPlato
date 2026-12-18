# Agent session state

This document describes how a panel keeps one value of its application's state for one of the user's conversations. The state is deleted with the conversation.

## Where each kind of data goes

Choose storage by how long the data lives:

| Data | Where it goes | Example |
| --- | --- | --- |
| Page state that belongs to one conversation and goes away with it | Agent session state (this document) | Which draft the conversation is editing, the view of each analysis turn |
| Files the user keeps independently of any conversation | [Application personal file space](application-files.md) | Saved scenes, maps and models |
| A cache that can be rebuilt from the conversation's artifacts | The browser's local cache, not the server | A preview image drawn from a conversation artifact |

Personal application files are not deleted with conversations. Conversation state kept there stays behind after the user deletes the conversation, and the application has to clean it up itself. The platform deletes agent session state with the conversation, whether the user deletes the conversation or it goes with a deleted workspace, account or data domain, and the application does not need to be open.

## Scope and identity

`useAgentSessionState` obtains its client from the current registered application entry; the application comes from the entry and a panel cannot supply another. Each conversation keeps one JSON value per application. All entries of the same application read the same value; different applications cannot read each other's.

The server verifies the signed-in identity and entry admission, and checks that the conversation belongs to the current user; a conversation that does not exist or belongs to someone else returns 404. Previews, agent run credentials and anonymous share links cannot read or write session state.

## SDK

Call it in the Vue `setup` of a registered panel:

```ts
import { useAgentSessionState } from "@ontomato/sdk/panel";

const sessionState = useAgentSessionState();

async function bindDraft(sessionId: string, draftId: string) {
  for (;;) {
    const { value, revision } = await sessionState.read(sessionId);
    try {
      return await sessionState.write(sessionId, { ...(value as object), draftId }, { revision });
    } catch (error) {
      if ((error as { code?: string }).code !== "SESSION_STATE_CONFLICT") throw error;
    }
  }
}
```

| Method | Behavior |
| --- | --- |
| `read(sessionId)` | Returns `{ value, revision }`; `{ value: null, revision: null }` when this application has never written |
| `write(sessionId, value, { revision })` | Writes any JSON value; pass the revision you read, or `null` for the first write; returns the new `{ revision }` |

Every write creates a new revision and retires the old one, including writing `null` to clear the value. A revision mismatch returns 412 `SESSION_STATE_CONFLICT`, meaning another write came first: read again, reapply the change to the new value and write again. The value is limited to 256 KiB of UTF-8 after JSON serialization.

## HTTP and errors

Requests require login credentials and the query parameter `use=<entry ID>`. Responses use `Cache-Control: private, no-store`.

| Method and path | Behavior |
| --- | --- |
| `GET /api/agent-session-state/:appId/:sessionId` | Reads `{ value, revision }` |
| `PUT /api/agent-session-state/:appId/:sessionId` | JSON body `{ value, revision }`, both required; returns `{ revision }` |

| HTTP / error code | Meaning |
| --- | --- |
| `400` / `INVALID_REQUEST` | Invalid conversation ID or body, or `revision` missing |
| `401` / `AUTH_REQUIRED`, `AUTH_INVALID` | Login missing or expired |
| `403` / `FORBIDDEN` | The entry or identity is not allowed |
| `404` / `APPLICATION_UNAVAILABLE` | The application or entry does not exist |
| `404` / `NOT_FOUND` | The conversation does not exist, was deleted, or belongs to someone else |
| `412` / `SESSION_STATE_CONFLICT` | Revision mismatch, or a value already exists on a first write |
| `413` / `SESSION_STATE_TOO_LARGE` | The value exceeds 256 KiB |
| `422` / `PREVIEW_WRITE_FORBIDDEN` | Called from a preview |
| `502` / `APPLICATION_UNAVAILABLE` | The application entry cannot be checked right now |
| `503` | Storage or a dependency is unavailable; read the revision to confirm an uncertain write |

There is no delete operation: the platform deletes the state with the conversation, and an application clears it by writing `null`.

## Related documentation

- [Application personal file space](application-files.md)
- [Interface entrypoints](interfaces.md)
