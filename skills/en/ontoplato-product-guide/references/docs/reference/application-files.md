# Application personal file space

This reference describes the panel SDK for saving personal files, importing conversation files, and supplying authorized resources with relative paths to editors.

## Scope and identity

`useApplicationFiles` obtains a file space from the current registered application entry, isolated by domain, stable application ID, and current user. The server verifies authentication and entry admission; callers cannot select a file owner. Previews and agent execution credentials cannot access this API. Standard panels and trusted components execute in the platform document; this API does not isolate malicious same-origin browser scripts.

Files reside in Workbench PostgreSQL; metadata, content, revisions and quota usage commit together, without an additional file service or 3D backend. Conversation deletion, staged-upload expiry, component upgrades and application source publication do not remove files; keep page state that belongs to one conversation and should go away with it in [agent session state](agent-session-state.md). Removing an application registration retains files, but its deleted entry can no longer access them. Creating another application with the same name does not inherit files; restoring access requires restoring the original stable application identity. Source-package exports do not include personal files. Deleting an entire domain removes its files, quotas and resource accesses through the existing domain cleanup process.

## SDK

Call the hook in a registered panel's Vue `setup`:

```ts
import { useApplicationFiles } from "@ontomato/sdk/panel";

const files = useApplicationFiles();
const root = `scenes/${crypto.randomUUID()}/`;
await files.writeFile(root + "models/model.glb", transformedModel, { ifNoneMatch: "*" });
const saved = await files.writeFile(root + "scene.json", JSON.stringify(scene), { ifNoneMatch: "*" });
const current = await files.readFile(root + "scene.json");
await files.writeFile(root + "scene.json", JSON.stringify(editedScene), { ifMatch: current.metadata.revision });
const url = await files.getResourceUrl(root + "scene.json");
```

The application supplies `transformedModel`, `scene` and `editedScene`. The platform does not interpret scene content. Save immutable resource paths first and the entry file last; configuration-only edits write only the entry file.

| Method | Behavior |
| --- | --- |
| `writeFile(path, data, options)` | Accepts File, Blob, ArrayBuffer, Uint8Array and UTF-8 strings; requires `ifNoneMatch: "*"` or `ifMatch: revision` |
| `readFile(path)` | Returns `{ data: Blob, metadata }`; content and metadata belong to the same revision |
| `statFile(path)` | Returns path, size, media type, modification time and revision without reading content |
| `listFiles({ prefix, cursor, limit })` | Returns immediate files, virtual child directories and `nextCursor`; default 50, maximum 200; prefix is empty or ends with `/` |
| `readSource(ref)` | Authorizes and reads the current user's conversation attachment or Skill artifact as a Blob |
| `getResourceUrl(path)` | Returns a temporary authorized URL retaining the full logical path; calls in the same directory reuse access |
| `openResourceAccess(root)` | Returns `{ id, baseUrl, expiresAt }`; root is empty or ends with `/` |
| `revokeResourceAccess(id)` | Revokes one resource access belonging to the current user and application |
| `copy(source, destination)` / `move(source, destination)` | Copies or moves a file or virtual directory, rejecting existing destinations; directory operations use one transaction |
| `remove(path, { recursive?, ifMatch? })` | Deletes files; nonempty directories require explicit `recursive: true`; optional `ifMatch` prevents deleting changed files |

Writes create virtual directories automatically; empty directory creation is unnecessary. Paths use NFC Unicode and reject absolute paths, empty segments, `.`, `..`, backslashes, control characters and `% ? # :`. A directory cannot be copied or moved into itself or its descendants. Moves delete the source only after the complete destination is written; failures roll back. Changing a display name does not require moving a directory.

## Conversation handover and resource access

Attachment references are `{ kind: "attachment", sessionId, path: "inputs/model.glb" }`; artifact references are `{ kind: "artifact", sessionId, artifactId }`. References must belong to Workbench conversations the current user may read. The application transforms the returned data and saves it with `writeFile`; arbitrary URLs and server filesystem paths are not accepted. Deleted or expired sources cannot be imported again; saved copies remain available. Reading does not automatically open a browser file picker.

Resource access lasts 15 minutes and permits reads only within the selected directory. Its URL ticket is a limited credential: do not persist it, embed it in a scene file, or send it to a model. JSON, models and textures store relative paths only; loaders can resolve `./` and `../`, but requests cannot leave the authorized root. Editors do not receive login tokens. The SDK attempts revocation on panel disposal; obtain a new URL after expiry. Previously loaded browser content cannot be recalled. Explicit revocation immediately prevents subsequent requests.

Workbench and the bundled gateway redact resource tickets in access logs. Custom proxies, monitoring and editor logs must redact them too. Raw resources use `private, no-store`, `nosniff`, restrictive CSP and no Referrer; unknown media types download as attachments.

## HTTP and errors

Ordinary endpoints require login credentials and a `use=<entry ID>` query parameter; the application ID is a locator revalidated by the server. Upload raw bytes as `application/octet-stream`, including JSON content. The SDK and server handle deployment prefixes.

| Method and path | Behavior |
| --- | --- |
| `GET /api/application-files/:appId` | Directory listing with `prefix`, `cursor`, `limit` |
| `GET /api/application-files/:appId/stat/*` | File metadata |
| `GET /api/application-files/:appId/files/*` | Content; `ETag` and URI-encoded `X-File-Metadata` describe this read |
| `PUT /api/application-files/:appId/files/*` | Conditional write: `If-None-Match: *` or `If-Match: "revision"` |
| `POST /api/application-files/:appId/source` | Read a structured source reference |
| `POST /api/application-files/:appId/resource-access` | Create access with JSON body `{ root }` |
| `DELETE /api/application-files/:appId/resource-access/:id` | Revoke access |
| `GET /api/application-file-resources/:ticket/*` | Read a file using a directory ticket without login credentials |
| `POST /api/application-files/:appId/copy` / `move` | JSON body `{ source, destination }` |
| `POST /api/application-files/:appId/remove` | JSON body `{ path, recursive?, ifMatch? }` |

| HTTP / error code | Meaning |
| --- | --- |
| `401` / `AUTH_REQUIRED`, `AUTH_INVALID` | Missing or expired login |
| `403` / `FILE_FORBIDDEN` | Entry, identity or directory scope denies access |
| `403` / `FILE_ACCESS_EXPIRED` | Expired, invalid or revoked resource ticket |
| `404` / `FILE_NOT_FOUND` | File absent in the current space |
| `412` / `FILE_REVISION_CONFLICT` | File already exists or update/deletion revision mismatch |
| `428` / `FILE_PRECONDITION_REQUIRED` | Write lacks exactly one precondition |
| `409` / `FILE_PATH_CONFLICT`, `DIRECTORY_NOT_EMPTY` | Path collision or missing recursive-deletion option |
| `413` / `FILE_TOO_LARGE`, `FILE_QUOTA_EXCEEDED` | File or quota limit exceeded |
| `429` / `FILE_ACCESS_LIMIT` | More than 64 simultaneous resource accesses in one space |
| `503` | Storage or dependency unavailable; after a network interruption read the revision to determine the write result |

## Limits and operations

Files allow 50 MiB; `.json` files allow 2 MiB. Conversation attachments retain their 20 MiB limit; panel operation staging retains 50 MiB and 15 minutes. These upload channels are distinct from persistent personal files. Model conversion may increase size; check output size before saving. Directory listings do not load model content; copying increases storage usage.

| Environment variable | Default | Purpose |
| --- | --- | --- |
| `APPLICATION_FILES_APP_QUOTA_BYTES` | `1073741824` | Total quota per domain, user and application |
| `APPLICATION_FILES_USER_QUOTA_BYTES` | `5368709120` | Total across a user's applications in one domain |

Quotas are positive integer byte counts no smaller than the single-file limit; restart Workbench after configuration changes. Database transaction locks protect concurrent quota checks. Startup migration creates independent file tables without moving or deleting existing data. PostgreSQL backups include file content; capacity planning must include WAL and backup overhead. Failed ordinary writes leave no partial records. Successfully saved resources not referenced by an entry remain charged to quota and require explicit application cleanup. Empty directories, historical versions, sharing and resumable uploads are outside this API.

## Related documentation

- [Agent session state](agent-session-state.md)
- [Apps and workbench](../capabilities/apps-and-workbench.md)
- [Interface entrypoints](interfaces.md)
