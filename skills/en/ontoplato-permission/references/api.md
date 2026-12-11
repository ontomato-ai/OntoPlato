# API Reference

This file describes APIs with member protection locks, organization-shared relative scopes, and position deletion alongside its own grants. Check the actual response contracts of the target deployment. Required capabilities: general user batch interfaces, organization grant lists, memberships in multiple organizations without a primary/secondary distinction, and readable parameter row conditions. Verify relevant interfaces according to the task: new organization snapshots include `grantScopes`, members include `locked`, and no longer contain `primaryOrg/manual/synced`; `account` elements in the new parameter catalog include `reference/type` (legacy versions were strings). When returned shapes or entry points do not match, report version discrepancies rather than converting them into legacy write requests with differing semantics. All paths are forwarded via the frontend: `<envUrl>/api/data-query<path in table below>`; use an authorized OntoPlato environment.

Read as needed: for user batch/keys see "General User and Credential APIs", for tree and affiliation see "Organizational Structure and Members", for positions and scopes see "Organization Grants and Positions", and for attributes and DSL see the subsequent eponymous sections. General interfaces only execute explicit commands; for company source synchronization see the eponymous section at the end of this document, which does not alter general command semantics.

## Connection and Identity

Use an authorized OntoPlato environment and intra-domain administrative identity with the request header `tk`. Reuse existing valid tokens directly when available; otherwise, first call `GET /sso/publicKey` on the target instance (unauthenticated; also forwarded via gateway `GET /api/auth/publicKey`) to retrieve the deployment's X.509 SPKI Base64 public key at `data.publicKey`, then RSA-encrypt both `loginCode` and `password` before submitting `POST /sso/doLogin` with `domainId`. RSA uses PKCS#1 v1.5, UTF-8 input, and Base64 output; OAEP or plaintext must not be used. Each deployment generates its own ephemeral RSA-2048 key pair on startup; if a submission returns `success:false` with `data:"AUTH_KEY_EXPIRED"`, refresh `GET /sso/publicKey` and retry once.

Wrap `data.publicKey` as PEM (`-----BEGIN PUBLIC KEY-----\n<publicKey>\n-----END PUBLIC KEY-----`), then use Node's `crypto.publicEncrypt({key, padding: crypto.constants.RSA_PKCS1_PADDING}, Buffer.from(value, "utf8")).toString("base64")` to generate the ciphertext. Use credentials in memory only; do not print ciphertext, passwords, or tokens in command output or delivery artifacts.

Upon successful login, `data.tk` is the subsequent token. When `data.requiresDomainSelection=true`, no token is returned; select the current target domain from the returned `data.domains` and log in again. Use `GET /user/getCur` to verify the current domain. Intra-domain APIs adhere strictly to the domain in credentials and cannot switch domains via the request body. Global queries, global deletions, and account activation/deactivation must use the domain-free `superAdmin` identity; ordinary domain administrators must not be treated as global administrators.

The request body is JSON. HTTP non-2xx or response `success:false` indicates failure; do not judge success solely by HTTP 200. When encountering 401/403, handle identity/permissions; do not automatically escalate to administrator or retry repeatedly.

## Read Operations

| Operation | Method & Path | Request Body & Result |
| --- | --- | --- |
| Current identity | GET `/user/getCur` | No request body |
| Current domain members | POST `/user/getUserInfoPage` | `{"pageNum":1,"pageSize":50,"cdt":""}`; members are in `data.data`, continue pagination according to `data.totalPages` |
| Exact global account lookup | POST `/user/findAccount` | `{"loginCode":"zhangsan"}`; returns id/loginCode/userName or null/empty; does not indicate enrollment in the current domain |
| Superadmin global account search | POST `/user/searchGlobalAccounts` | `{"keyword":"Zhang","pageNum":1,"pageSize":50}`; page items contain id/loginCode/userName/enabled/domains; domain-free `superAdmin` only; pagination structure described below |
| Available parameter catalog | GET `/user/getPermissionAttributeNames` | `data` is `{account:[params],custom:[params]}`, where params are `{name, reference, type}`; see next section |
| Data field metadata | POST `/admin/getMetas` | `{}`; read classes and fields in `data.classDef` |
| Policy list | POST `/post/getPostInfoPage` | Same pagination format; `postType=1` management ops, `postType=2` business data, `postType=3` entrypoints & objects |
| Single policy profile | POST `/post/getPostById` | `{"id":"POLICY_ID"}` |
| Interface function group catalog | GET `/platform/governance/policy-configuration/management-catalog` | Returns owner-declared function groups (`groupId`, localized name, supported `levels`, operation count, and operation details) |
| Policy interface function groups | POST `/platform/governance/policy-configuration/management` | `{"policyId":"POLICY_ID"}`; returns granted `{groupId, access}` entries on a `postType=1` policy |
| Replace policy interface groups | POST `/platform/governance/policy-configuration/management/replace` | `{"policyId":"POLICY_ID","groups":[{"groupId":"members","access":"READ"}]}`; replaces the full set |
| Policy row/column rules | POST `/platform/governance/policy-configuration/data` | `{"policyId":"POLICY_ID"}`; `data` is an array of rules |
| Policy object grants | POST `/platform/governance/policy-configuration/objects` | `{"policyId":"POLICY_ID"}`; returns all entrypoint and object grants on a `postType=3` policy |
| Role list | POST `/role/getRoleInfoPage` | Same pagination format |
| Role associated policies | POST `/role/getRolePosts` | `{"id":"ROLE_ID"}`; returns array of relations; read `postId` |
| Role directly associated users | POST `/role/getRoleUsers` | `{"id":"ROLE_ID"}`; returns array of relations; read `userId` |
| Organizational relationships | GET `/organization/snapshot` | Contains units, memberships, positions, assignments, roleGrants, grantScopes; memberships contains `locked` (1 locked, 0 unlocked); assignments regardless of source; memberships have no primary/secondary distinction |
| Effective permissions | POST `/user/getEffectivePermissions` | `{"userId":"TARGET_USER_ID"}`; reads individual, organization rollup, and final data permissions along with sources |

The above paginated queries all return `data: {pageNum,pageSize,totalRows,totalPages,data:[records]}`. Read the current page from `data.data` and traverse up to `data.totalPages`; `keyword` for global accounts is candidate retrieval, which must still be precisely verified by `id` or `loginCode`.

The member list `cdt` searches by name, not by exact login name. After obtaining candidates via pagination, verify precisely using `id` or `loginCode`; do not treat the first fuzzy match as the target, nor assume that finding a global account means it has already joined the current domain.

## General User and Credential APIs

### Batch User Profiles and Domain Enrollment

`POST /user/importUserBatch` takes a non-empty array as its request; single or multiple entries use the same channel:

```json
[
  {"loginCode":"zhangsan","userName":"Zhang San","email":"zhangsan@corp.example"},
  {"loginCode":"lisi","notes":"Explicitly updated note for this run"}
]
```

`loginCode` is required and cannot be blank, cannot be duplicated in the same batch, and matches existing accounts precisely. Optional profile fields are `userName/mobileNumber/email/imsAdress/notes`: missing or null fields for existing accounts are preserved; explicit `""` clears optional profile fields; when `userName` is provided, it cannot be blank. When a new account is not provided with `userName`, it is displayed using `loginCode`.

Non-existent accounts are pre-created and enrolled as ordinary members into the current domain; existing accounts are reused and enrolled into the current domain when needed. New accounts have no default local password; passwords, roles, organizations, position assignments, permission attributes, and administrator status of existing accounts remain unmodified. Disabled, deleted, or built-in system accounts are not permitted to be restored or escalated via this entry point. Fields not belonging to this DTO (such as passwords, roles, organizations) are ignored by the framework and produce no changes; a successful response cannot be used to infer that these fields were processed.

A batch succeeds or fails as a whole; errors identify corresponding accounts or input positions. Unmentioned individuals remain unchanged; departures are not inferred. Response example:

```json
{"success":true,"data":[
  {"loginCode":"zhangsan","userId":"u1","created":true,"joined":true},
  {"loginCode":"lisi","userId":"u2","created":false,"joined":false}
]}
```

`created` indicates a newly created account; `joined` indicates newly joined into the current domain. Retrying with identical input does not duplicate accounts or domain members; after saving, read actual profiles by target ID to verify.

### Explicit Identity and Membership Operations

| Operation | Method & Path | Request Body & Boundaries |
| --- | --- | --- |
| Add existing account to current domain | POST `/user/addMember` | `{"userId":"u1","roleIds":[]}`; explicitly joins this time; errors if already a member; roles must belong to current domain |
| Remove from current domain | POST `/user/deleteByIds` | `["u1"]`; revokes current domain admission, organizations, assignments, attributes, and direct grants; retains global account and other domains; built-in domain administrator is protected |
| Set local password | POST `/user/resetUserPasswdByAdmin` | `{"userId":"u1","newPasswd":"RSA_CIPHERTEXT"}`; follows the RSA protocol above; password affects login across domains for this account |
| Global enable/disable | POST `/user/setGlobalUserEnabled` | `{"userId":"u1","enabled":false}`; `enabled` must be an explicit JSON boolean; missing/null/string/number will fail; domain-free `superAdmin` only; built-in accounts cannot be disabled |
| Global deletion | POST `/user/deleteGlobalByIds` | `["u1"]`; domain-free `superAdmin` only; follows original global deletion protections; not a current domain removal |

Disabling retains organization affiliations, sessions, and Key hashes, but subsequent token/Key identity admission fails. After re-enabling, valid and unrevoked original credentials can be restored. Use `searchGlobalAccounts` to verify `enabled` by stable ID; actual domain affiliations of disabled accounts are still returned. This can only verify account status and domain membership. To verify whether specific organization and position relationships are retained, compare `/organization/snapshot` before and after operations under valid credentials for the corresponding domain; domain-free queries do not return organizations/positions. Key revocation uses the revocation endpoint in the next section; do not implicitly modify `enabled` via profile imports.

The legacy `/user/saveOrUpdate` remains available for full member form saving/manual creation, writing complete profiles and direct roles; creation requires an encrypted password. Scattered profile modifications should use the new batch entry point without overwriting unrelated states with a full form that omits fields.

### API Keys

Each member can hold several Keys per domain; a Key acts with that member's identity and permissions in the domain (request header `X-API-Key`). Members manage their own Keys:

| Operation | Method and path | Body and notes |
| --- | --- | --- |
| List own Keys in this domain | GET `/user/apiKeys` | Returns `id`, `name`, `createdAt`, `lastUsedAt`; never plaintext |
| Create | POST `/user/apiKeys/create` | `{"name":"scripts"}`; the response carries the plaintext `apiKey` this once only |
| Delete | POST `/user/apiKeys/delete` | `{"id":"k1"}`; stops working immediately |

Creating and deleting accept only an interactive login; API Key sessions and agent executions are refused. Getting a Key for someone else goes through administrator batch issuance, which likewise accepts only the administrator's interactive login (`tk`).

Administrator batch issuance `POST /user/issueApiKeyBatch`:

```json
{"userIds":["u1","u2"],"regenerate":false}
```

`userIds` is a non-empty, non-duplicate list of valid member IDs in the current domain; the server names each issued Key "Issued by administrator" in the request language. When `regenerate` is omitted or `false`, one Key is issued only to members without any Key, skipping the others; `true` first revokes all existing Keys of each listed member, then issues one new Key each. Invalid targets cause the entire batch not to be written. Concurrent default issuance will not overwrite each other.

```json
{"success":true,"data":[
  {"userId":"u1","loginCode":"zhangsan","issued":true,"apiKey":"plaintext_returned_this_time"},
  {"userId":"u2","loginCode":"lisi","issued":false,"apiKey":null}
]}
```

Only results with `issued=true` contain plaintext. Write results directly to a local delivery file: use the user-specified path if provided; otherwise, create a file readable only by the current user in a non-public task output directory and report its location; do not block issuance due to a missing filename; do not expand in the console; the server does not store recoverable plaintext. When a response is lost, calling again with default parameters may show skipped, and plaintext cannot be recovered from hashes—explicit re-issuance is required to obtain new plaintext.

`POST /user/revokeApiKey` accepts `{"userId":"u1"}` and revokes all of that member's Keys in the current domain without affecting other domains.

## Organizational Structure and Members

`GET /organization/snapshot` returns organizations, members, positions, assignments, role grants, and shared scopes for the current domain. Organization/position IDs are obtained from this snapshot; member `userId` is obtained from user interfaces.

| Operation | Method & Path | Request Body |
| --- | --- | --- |
| Create/edit organization | POST `/organization/unit/save` | `{"id":null,"parentId":"0","name":"Company","description":"","sort":0}`; returns organization ID; editing includes original `id`; creating a sub-organization fills the real parent organization ID |
| Delete organization | POST `/organization/unit/delete` | `{"id":"ORG_ID"}`; must clean up sub-organizations, positions, and grant references first; deletion cleans up all membership relationships, including locked relationships |
| Join organization | POST `/organization/membership/save` | `{"userId":"u1","orgId":"sales"}`; new relationships are unlocked; duplicate joins retain locks and assignments |
| Remove from organization | POST `/organization/membership/remove` | `{"userId":"u1","orgId":"sales"}`; errors if locked or non-existent; otherwise removes membership and revokes all position assignments in that organization within the same transaction; returns `data:true` |
| Lock/unlock membership | POST `/organization/membership/lock` | `{"userId":"u1","orgId":"sales","locked":true}`; `locked` is required, `true` to lock, `false` to unlock; missing/null errors; relationship must already exist; returns `data:true` |

One domain has one tree; the root `parentId` is the string `"0"`. Modifying `parentId` expresses an explicit move and must not form cycles. Organizational memberships have equal status, without `primary` or `newPrimaryOrgId`; adding an organization does not automatically generate grants. There is no implicit full-cycle synchronization transaction between independent interface calls; after a failure, read back successful operations before deciding the next step.

## Complete Organization Membership Replacement

`POST /organization/membership/replace` accepts a confirmed complete organization roster without reading or interpreting external sources. Use an identity in the current domain authorized for this endpoint.

```json
[
  {"userId":"u1","orgIds":["north","sales"]},
  {"userId":"u2","orgIds":[]}
]
```

Each entry represents the complete set for that user in the current domain: relationships still listed retain locks and position assignments; newly added relationships are unlocked; unlisted relationships are removed, atomically revoking position assignments in those organizations. Omitting any locked relationship results in the entire batch being rejected. In the example above, if `u1`'s `sales` relationship is locked, listing it retains it; `u2` can only be cleared if all their relationships are unlocked.

The request array must be non-empty, `userId` cannot duplicate, and `orgIds` must be provided and non-null; users must be valid members of the current domain, organizations must belong to the current domain, and IDs cannot be blank. Unlisted users are unaffected. One request constitutes one transaction; upon success, it returns the number of users whose memberships actually changed (in the example above, at most 2; counting 0 if original sets are identical). Multiple independent requests do not form a multi-request transaction.

Absence, read failure, or incompleteness in source data cannot be replaced with `[]`. For new accounts, use `importUserBatch` first to obtain `userId` and join the domain; this endpoint does not assign positions, create accounts, or infer departures. New locks are set only via the `lock` endpoint; other fields in the request body have no effect.

The legacy `/organization/sync/memberships/save` has been removed with no legacy request alias. Service startup refreshes the interface catalog; non-domain administrator callers must be explicitly granted permission for the new endpoint.

## Organization Grants and Positions

### Position Assignments

`POST /organization/position/state/save` saves the complete position state and returns the position ID:

```json
{"id":null,"orgId":"sales","name":"Vice General Manager","description":"In charge of East China","assigneeIds":["u1"]}
```

Editing uses the original `id` and `orgId`; a position cannot be directly moved to another organization. `assigneeIds` is the complete set of assignees; `[]` clears assignments; initial values should be retrieved from `snapshot` to preserve individuals not requested to change. Assignments do not distinguish sources; synchronizing assignments is not supported.

Assignees must already belong to this organization; saving or revoking assignments does not change membership or locks. Assignments are retained as long as membership remains valid; removing from an organization revokes all assignments in that organization in tandem. Positions do not accept `roleIds` or `aggregatesSubtreeOrgRows`. Deletion uses `POST /organization/position/delete {"id":"POSITION_ID"}`: the position's own grants (roles and scopes) are deleted together within the same transaction; deletion is rejected if assignees remain, or if referenced by scopes of other grants.

### Recipients and Shared Scopes

Each recipient has only one grant, which may contain both roles and shared data.

| Recipient `grantType` | `sourceId` | Who Receives the Grant |
| --- | --- | --- |
| `organization` | Organization ID | Direct members of that organization |
| `subtree` | Organization ID | Members of that organization and its sub-organizations |
| `position` | Position ID | Current assignees of that position |

| Scope `scopeType` | `targetId` | `userId` | Shared Organization Source |
| --- | --- | --- | --- |
| `organization` | Organization ID | `null` | Direct members of that organization |
| `subtree` | Organization ID | `null` | Members of that organization and sub-organizations |
| `position` | Position ID | `null` | Organization grants obtained by assignees in the position's organization |
| `member` | Organization ID | Member ID | Organization grants obtained by that individual in the designated organization |
| `self_descendants` | `null` | `null` | Members of sub-organizations relative to the recipient's organization |
| `self_subtree` | `null` | `null` | Members of the base organization and its sub-organizations |
| `self_organization` | `null` | `null` | Direct members of the base organization |

Baselines for relative scopes (`self_*`): `organization`/`subtree` recipients take each covered member's own member organization; `position` takes the organization to which the position belongs; when one person belongs to multiple organizations, they are expanded separately and unioned. `targetId` and `userId` must be `null`; empty strings will be rejected. When creating a new root organization, the system creates a preset grant for that root in the same transaction: `{grantType:"subtree", sourceId:<rootID>}` with scope `self_descendants` and no roles. This is a regular grant that can be edited or deleted, and will not be recreated if deleted.

Scopes can combine any organizations, positions, or designated members within the current domain without altering recipients' organizational affiliations. Role definitions and all references must belong to the current domain. Adding a `member` scope requires that the membership currently exists; scopes already in the original grant whose members have left may be retained as-is, remaining temporarily inactive, and will restore upon re-entry. Disabled or non-domain covered subjects do not contribute shared rows; other valid subjects continue calculation.

### Create, Edit, and Delete Grants

`POST /organization/grant/save`, for example, sharing the entire sales department with the General Manager position:

```json
{
  "original":null,
  "recipient":{"grantType":"position","sourceId":"gm"},
  "roleIds":[],
  "scopes":[{"scopeType":"subtree","targetId":"sales","userId":null}]
}
```

Sharing East China and a designated member in another organization with the Vice General Manager position:

```json
{
  "original":null,
  "recipient":{"grantType":"position","sourceId":"deputy"},
  "roleIds":[],
  "scopes":[
    {"scopeType":"subtree","targetId":"east","userId":null},
    {"scopeType":"member","targetId":"presales","userId":"u2"}
  ]
}
```

`original` being `null` indicates creation; if the recipient already has a grant, it will be rejected. Editing provides the original grant's complete `{grantType,sourceId}`, with other fields providing the new state; `recipient` can be changed to another current-domain object that does not yet have a grant, with removal of the old grant and writing of the new grant completing in the same transaction. An `original` of `{}`, missing type/ID, or not corresponding to an existing grant in the current domain will fail, rather than acting as a wildcard.

Both `roleIds` and `scopes` are **complete lists** and are required; `[]` explicitly clears the corresponding portion; both cannot be empty simultaneously. First aggregate the original list from `roleGrants`/`grantScopes` in `snapshot` by `grantType+sourceId`, then perform additions and deletions for this run, retaining parts not requested to change. Delete an entire grant via `POST /organization/grant/delete`:

```json
{"grantType":"position","sourceId":"deputy"}
```

When changing "direct members view all" to position division of duties, edit the `recipient` of that shared grant; do not retain the broad grant while reporting that the VP has been restricted by a narrow scope. Roles are assigned to recipients personally, while shared scopes take real organization-granted rows of covered personnel; the two do not apply a manager's role to subordinates' parameters.

Deleted URIs such as `/organization/subtree/roles/replace` are no longer used. Legacy fields such as primary/concurrent or position roles/duties on retained URIs are not read and may be ignored by the framework; do not infer from HTTP 200 that legacy fields took effect.

## Batch Import User Attribute Arrays

`POST /user/importPermissionAttributes` accepts a JSON array; a single request saves directly without requiring a second commit. Use an intra-domain administrative identity with permission for this interface. The API catalog is automatically refreshed upon service startup; the domain administrator role possesses the enabled new interface, while other calling identities must be explicitly granted this interface in their management policies—do not bypass established authorization boundaries by switching to administrator credentials.

```json
[
  {"userId":"u1","attributes":{"负责区域":["华东","华南"]}},
  {"userId":"u2","attributes":{"工号":["E002"],"负责区域":[]}}
]
```

The response `data` indicates the count of updated users, returning `2` in the successful example above. Only operates on the domain bound to the current identity; specifying other domains in the request body is not allowed.

- Each `userId` must be an existing member of the current domain; duplicates within the same request are not allowed. `attributes` is a non-empty object whose values are arrays of strings; single values are also represented as arrays.
- Only attribute keys provided in the request are replaced; unprovided keys are retained, and `[]` clears the corresponding key. Attributes of individuals outside the roster will not be deleted.
- Attribute names are trimmed of leading/trailing whitespace and cannot be blank or duplicated; `id/name` follow existing reserved rules. Values are trimmed of leading/trailing whitespace, empty values, and duplicate values.
- A single request succeeds or fails as a whole. The endpoint does not modify account profiles, passwords, roles, or organizations, and does not automatically create accounts or enroll members into domains.
- Manual editing on UI pages continues to save the same intra-domain attributes; imports and manual writes share the same persistence boundary. After success, read the member list to verify actual values.

Do not use `/user/saveOrUpdate` for batch attribute maintenance in skills: it saves full profiles and direct roles simultaneously, where omitted fields may clear unrelated data. Member editing on UI pages continues to use that full save interface, but attribute tasks in skills must use the dedicated import endpoint exclusively.

## Deriving User Attributes from an Ontology Class

When the values already live in an ontology class (for example, an employee class holding both the employee number and the enterprise WeChat account), do not import a copy as attributes. Define a derived attribute instead: when permissions are checked, the platform reads the values from that class for the current account. Requests act only on the domain bound to the calling identity.

- `GET /user/getPermissionAttributeSources`: lists the domain's definitions (same view permission as the parameter catalog).
- `POST /user/savePermissionAttributeSource`: creates a definition or replaces the one with the same name. Requires the "Define derived member permission attributes" management operation, and the caller must be a domain administrator or hold full data access: a definition reads the source class with full data access, so a narrower reader must not use it to read fields they cannot see.
- `POST /user/deletePermissionAttributeSource` with body `{"attrName":"工号"}`: deletes a definition; same permission.
- The "User attributes" page of permission management maintains the same definitions with the same checks; a refusal's reasons come in the language of the request, and the page shows each under its field.

```json
{"attrName":"工号","className":"员工","matchField":"企业微信账号","accountField":"loginCode","valueField":"工号","match":"ignoreCase"}
```

Meaning: a member's `工号` is the `工号` of every `员工` record whose `企业微信账号` equals the member's login name ignoring case; several records all count, as an array.

- `accountField` must identify one account: `loginCode` or `id` (names or emails can be shared and would hand one person's values to another); `matchField` and `valueField` must be existing varchar/text fields of the class, checked on save.
- An attribute name has one source only: a definition is refused while members of the domain still store values under that name (clear them first by importing `[]`); once defined, imports, page edits, and identity-plugin directory synchronization that write the same name are refused.
- Conditions still reference `{{principal.工号}}`. Values are read when permissions are checked, so a changed source record applies on the next request without any synchronization.
- The source class is read regardless of the current user's own data permissions; the values only bind conditions and are never returned to the user.
- `match` is the match mode: `exact` (case-sensitive, the default when omitted) or `ignoreCase` (both sides lowercased before comparing; stored values are not changed, and records differing only in case all count). The enterprise WeChat plugin lowercases login names by default while the source class usually keeps the original spelling; use `ignoreCase` then. `ignoreCase` reads every record of the source class before comparing (once per derived attribute in one permission computation), and fails when the class holds more records than one read returns; the error names the attribute and class. Then use `exact`, or store the source field in lowercase and use `exact`.
- When the source class cannot be read (data source failure, deleted class or field, more matching records than one read returns), queries that reference the attribute fail with an error instead of treating it as missing.
- The member page's "Roles and Organization" tab shows each derived attribute's source read-only, and its values only to readers with column permission on the source field. They cannot be edited there.

## User Parameter Catalog

```json
{
  "account": [
    {"name":"id","reference":"{{account.id}}","type":"string"},
    {"name":"loginCode","reference":"{{account.loginCode}}","type":"string"},
    {"name":"userName","reference":"{{account.userName}}","type":"string"}
  ],
  "custom": [
    {"name":"负责区域","reference":"{{principal.负责区域}}","type":"array"}
  ],
  "derived": [
    {"name":"工号","reference":"{{principal.工号}}","type":"array",
     "source":{"attrName":"工号","className":"员工","matchField":"企业微信账号","accountField":"loginCode","valueField":"工号","match":"ignoreCase"}}
  ]
}
```

`account` is fixed to seven account fields: `id/loginCode/userName/mobileNumber/email/imsAdress/notes` (example only lists the first three), with `type:"string"`, retrieving global profile data of the subject account, trimmed of leading/trailing whitespace, with whitespace treated as missing. `custom` contains custom attributes already saved by existing members in the current domain, with `type:"array"`, retrieving the subject's attribute value array in the domain where the rule resides, with empty arrays treated as missing; attribute names never saved by anyone will not appear in the catalog, but can still be written into conditions, where they will be evaluated as missing values. `derived` lists the domain's derived attributes; they are referenced like `custom`, and `source` says which class field they are read from. `reference` already escapes `{`, `}`, and `\`; write them into conditions as-is without manual assembly.

The two sources are independent; a custom `email` will not be overwritten by the account's `email`. `id` and `name` under `principal` (case-insensitive) are reserved and unavailable; reference `{{account.id}}` and `{{account.userName}}` instead.

## Saving Row and Column Rules

If creating a new policy is needed, `POST /post/saveOrUpdate` uses `{"id":null,"postName":"Data Policy Name","postType":2,"postDesc":"Purpose","parentId":"0","sort":0}`, taking response `data` as the policy ID. Check whether the target already exists first; after a failure, read back first to avoid duplicate creation; retain other fields when updating existing profiles.

`POST /platform/governance/policy-configuration/data/save` saves a "policy + resource + permission dimension". Retrieve existing records for that policy first; when updating, include the corresponding record `id`, keeping other resources and dimensions unchanged. `permission` is a JSON **string**, generated by JSON serialization, and must not be manually escaped.

Row rule request (`permission` is the serialized string of the condition below):

```json
{
  "postId": "POLICY_ID",
  "className": "ResourceClassName",
  "dataType": 1,
  "permission": "{\"operator\":\"logic\",\"or\":[{\"field\":\"owner\",\"operator\":\"=\",\"value\":\"{{account.userName}}\"},{\"operator\":\"logic\",\"and\":[{\"field\":\"region\",\"operator\":\"in\",\"value\":\"{{principal.负责区域}}\"},{\"operator\":\"logic\",\"or\":[{\"field\":\"supporters\",\"operator\":\"=\",\"value\":\"{{account.userName}}\"},{\"field\":\"supporters\",\"operator\":\"like\",\"value\":\"{{account.userName}}、%\"},{\"field\":\"supporters\",\"operator\":\"like\",\"value\":\"%、{{account.userName}}、%\"},{\"field\":\"supporters\",\"operator\":\"like\",\"value\":\"%、{{account.userName}}\"}]}]}]}"
}
```

Namely the condition (the owner field stores name; presales supporters field stores a comma/pause-separated name roster with no spaces, such as `张三、李四`): all records owned by the user, plus records within the user's responsible region where the user appears in the supporters roster:

```json
{"operator":"logic","or":[
  {"field":"owner","operator":"=","value":"{{account.userName}}"},
  {"operator":"logic","and":[
    {"field":"region","operator":"in","value":"{{principal.负责区域}}"},
    {"operator":"logic","or":[
      {"field":"supporters","operator":"=","value":"{{account.userName}}"},
      {"field":"supporters","operator":"like","value":"{{account.userName}}、%"},
      {"field":"supporters","operator":"like","value":"%、{{account.userName}}、%"},
      {"field":"supporters","operator":"like","value":"%、{{account.userName}}"}]}]}]}
```

The four branches of the roster correspond to "sole person, listed first, listed in the middle, listed last", thus matching full names only; `"%{{account.userName}}%"` is a substring match, which would allow "Zhang San" to match records listing only "Zhang Sanfeng", and must not be used for roster authorization. If delimiters differ, replace the pause mark according to actual data.

Condition structure follows standard DSL: top-level `operator:"logic"`; logical nodes have exactly one of `and`, `or`, `not` and must be non-empty; `not` can wrap only one condition; comparison nodes consist of `field`, `operator`, `value`, with operators being `=`, `!=`, `>`, `>=`, `<`, `<=`, `between`, `like`, `in`, `is`, `is not`. Parameters are written inside string values:

| Position | Account Parameter (string) | Custom Attribute (array) |
| --- | --- | --- |
| Entire value: `"value":"{{…}}"` | Used for `=`, `!=`, `like`, comparisons, etc.; must be written as a list for `in`/`between` | Can only be used for `in`, retained as an array |
| Concatenated in text: `"%{{…}}%"` | Allowed, multiple parameters can be combined | Rejected |
| List element: `["East China","{{…}}"]` | Allowed, mixed with literal values | Rejected |

- Fields referencing parameters must exist and be varchar/text; no field tagging is required.
- Unescaped `{{` must be a valid reference. Literal characters `{`, `}`, `\` must be preceded by `\`, e.g. literal `{{` is written as `\{{`, which is `"\\{{"` in JSON strings; other `\` characters are preserved as-is.
- Subject values are substituted verbatim as data, without re-parsing `{{`, quotes, or operators within them. In `like` text, `%`, `_`, and escape characters inside substituted values match only the literal characters themselves; only `%` and `_` written into the template act as wildcards.
- A `like` condition can include `"escape"` from standard DSL: exactly one character, where the character following the escape character is matched literally, identical to SQL `LIKE … ESCAPE`. If written on fixed conditions, it executes accordingly; when `like` references parameters and omits it, the backend defaults to `"escape":"\\"` (`\` escapes the next character; literal `%` is written `\%`); if specified, that character is used to escape substituted values. Escaped conditions are visible in `rowPermissions` within effective permissions. An `escape` that is not a single character, not on a `like`, or whose value is not text will cause an error on save; orphan escape characters before parameters or at the end also produce errors.
- M3 data sources cannot verify support for escaping: escaping is removed for execution only when conditions contain no literal `%`, `_`, `\`; otherwise the query errors ("cannot match a literal %, _ or \"), rather than broadening scopes. Fixed `like` conditions without `escape` and `in` conditions are unaffected.
- Comparison with missing values results in "unknown" (identical to comparisons with NULL in SQL), considered neither true nor false: in an `or`, other satisfied parts still yield rows; `and` will not hold; wrapping unknown with `not` remains unknown and does not grant access. The list `in ["East China","{{account.notes}}"]` when `notes` is missing evaluates to true for East China rows and unknown for other rows; wrapping with an outer `not` yields no rows, which is not equivalent to `not in ["East China"]`. Empty values are not replaced with empty strings or `%%`.
- `not` is executed natively by data sources: in relational databases, rows where the field itself is NULL remain unknown under `not` and are not returned; in Elasticsearch, `not` behaves like `!=` via `must_not`, returning documents where the field does not exist. This applies only to missing data fields; missing user parameters follow the previous rule and do not grant access.
- Error `message` on save failure points out the position, field, parameter, and reason; for example, writing the region condition above with `=`: `Row condition or[1].and[0] (field region): {{principal.负责区域}} is an array and can only be the whole value of an in condition, not =`. Modify according to the hint; do not alter operations or remove conditions just to pass validation.
- Legacy object notation `{"source":…,"attribute":…}` will be rejected; existing rules were converted during upgrade, and new writes must use placeholders. The `escape` key on 4.0 conditions did not take effect at the time and was removed during upgrade to preserve the original match scope; not seeing it when reading back rules that existed prior to upgrade is normal—do not re-add it. Newly written `escape` values after upgrade save and execute normally.

Rules only store parameter references—**do not hardcode Zhang San's specific array into shared rules**.

Column rules use the same endpoint with `dataType:2`, where `permission` is a JSON string such as `{"region":1,"amount":1}`. Field visibility levels: 0=invisible, 1=visible, 2=grouping only. Configure according to user requirements, retaining fields not requested to change; granting columns only without row rules may produce all-row sources.

Field tagging prerequisites and `/admin/setClassAttrPermissionField` have been removed from this contract; configuration is permitted as long as the field exists, its type is valid, and the rule structure is sound. Do not delete row conditions to bypass genuine validation errors.

Re-invoke policy rule read endpoints after saving to verify. The legacy frontend "Save All Configurations" also saves rows and columns in separate calls; a failure does not imply rollback of previously successful items.

## Granting Policies to Users or Organizations

When creating a regular role is required, `POST /role/saveOrUpdate` uses `{"id":null,"roleName":"Role Name","roleType":0,"roleDesc":"Purpose"}`; response `data` is the role ID; `roleDesc` cannot be omitted as null. Read existing roles first to prevent duplicate creation. This data role does not automatically provide menus/APIs; do not grant administrator roles merely to supply functionality.

The following operations all **replace the entire relation set**: read the complete original set first, add or remove specified IDs for this run, and retain the remainder:

| Operation | Method & Path | Request Body |
| --- | --- | --- |
| Associate role with policies | POST `/role/addRolePostRlt` | `{"roleId":"ROLE_ID","postIds":["RETAINED_POLICY_ID","TARGET_POLICY_ID"]}` |
| Grant role directly to users | POST `/role/addRoleUserRlt` | `{"roleId":"ROLE_ID","userIds":["RETAINED_USER_ID","TARGET_USER_ID"]}` |

Organization shared grants and position grants uniformly use `grant/save` described above. When reading `roleGrants`, match both `grantType` and `sourceId`; do not confuse "direct only" with "including sub-organizations", nor omit `grantScopes` for the same object. When modifying only an attribute or row condition, do not create accounts, organizations, positions, or new grants by default.

### Other Existing Role and Policy Operations

| Operation | Method & Path | Request Body / Result |
| --- | --- | --- |
| Delete role | POST `/role/deleteById` | `{"id":"ROLE_ID"}`; unbind role associations first; follows server-side deletion protections |
| Delete policy | POST `/post/deleteById` | `{"id":"POLICY_ID"}`; does not equal deleting organizations or positions |
| Delete one row/column config | POST `/platform/governance/policy-configuration/data/delete` | `{"id":"CONFIG_RECORD_ID"}`; read to locate first; cannot use resource name instead of record ID |

Permission policies fall into three types (`PolicyTypes`): interface permission policies (`postType=1`, granting explicit highest level `READ` or `CHANGE` per owner-declared function group, where `CHANGE` satisfies `READ` in mixed groups), business data policies (`postType=2`, configuring row/field rules per domain class with `fullData=1` for full business data access), and entrypoint & object policies (`postType=3`, granting specific entrypoints and their associated panels, projections, components, agents, Actions, and metrics). After reading the original complete set, add or remove only explicit items for this run; do not grant callers all interfaces or administrator roles just to configure organizational scopes. Multiple policy/rule requests do not constitute a single overall transaction; read back actual state after failures.

## Result Verification

In `getEffectivePermissions`, `subjectDataPermission` represents individual sources, `managedOrganizationDataPermission` represents shared organization data rows, and `effectiveDataPermission` represents final results. `organizationRoleGrants` lists role sources, while `organizationPaths/positionPaths/memberAccounts` provide display names.

Each entry in `organizationShares` has the structure `{share, organizationIds, coveredUsers, roles:[{roleId, roleName, contributors, rows}]}`:

- `share`: Recipient and scope. Relative scopes generate one entry per base organization of the visitor, with the base placed in `share.targetId`.
- `organizationIds`, `coveredUsers`: Organizations actually covered by the scope and current user count.
- `roles`: Organization-source roles obtained by individuals within the scope, along with row conditions and all-row status contributed by each role.

`managedOrganizationDataPermission` is the union of all `rows`. Legacy `managerOrgIds` and `positionNames` have been removed.

Conditions with substituted values appear in `rowPermissions`. In shared organization data, conditions are evaluated per valid covered member and merged with `or`; however, when the entire rule contains only a single reference and is merely an `=` or `in` comparison, member values are deduplicated and merged into a single `in`. The Oracle adapter splits `in` clauses with more than 1,000 values into multiple segments connected by `or`. Conditions are rewritten into equivalent forms when "the result is true", so missing parameters do not appear as empty values: `or` retains only potentially true portions, becoming `field is null and field is not null` when impossible to be true. During verification, check `fullData`, `fullRowPermissions`, and actual `rowPermissions` simultaneously to avoid misreporting narrow rules overridden by all-row sources as successful restrictions.

When valid credentials and query authorization of target ordinary members are available, verification can be conducted via the query entry point actually used by that member. When using the question-answering interface, call `POST /abcHarness` with request `{"question":"Verification question"}`; the response is SSE, requiring full consumption of events and data result verification—do not rely solely on connection 200. Administrator configuration tokens cannot impersonate target member query tokens. Without target credentials, explicitly declare that only configuration read-back and backend permission views were verified.

## Managing Entrypoint and Object Policies (`postType=3`)

Entrypoint and object policies (`postType=3`) control which UI entrypoints a role can enter, as well as `CREATE`, `VIEW`, `USE`, `EDIT`, and `EXECUTE` grants on objects such as `ACTION`, `WORKFLOW`, `AGENT`, `METRIC`, `APPLICATION`, `PANEL`, `PROJECTION`, `COMPONENT`, `READ_FUNCTION`, `WRITE_FUNCTION`, and `TRIGGER`.

**Important boundary:**

- Changing entrypoint and object grants is a human-confirmed write operation and **does not expose a direct data-engine write endpoint for external CLIs or domain-admin tokens** (data-engine routes `/authorization/policies/{entry-roots,entries:grant,access:inspect}` are internal workbench-service RPCs and return `403 Workbench service authorization is required` if called directly with a user token).
- Official paths to manage `postType=3` grants:
  1. **Governance UI page or in-platform page operations**: open `/permissions/policies` (Permissions → Permission policies; policy detail route `/permissions/policies/detail?selected=<policyId>`), select the target `postType=3` policy, check entries directly in the application tree on the **Entries** tab (checking brings in runtime-called objects, unchecking revokes exclusive objects with Undo, and Save commits once; live gaps beside checked entries can be filled via **Fill** / `permissionPolicies.fillEntryGaps`), and filter by kind / search by name on the single **Objects** tab to edit object tiers and creatable object kinds (inside platform conversations, pair with `ontoplato-page-operator` to fill forms and request explicit user confirmation).
  2. **Unified Permissions tab on every object detail page**: panels, projections, base components, applications, agents, metric views, read/write functions, actions, workflows, and task triggers all expose the unified **Permissions** tab (`ObjectPermissions`, read `objectPermissions`, operation `permissionPolicies.changeObjectPermission`) to view author / platform built-in explanations, toggle domain-wide access, add to policies, change tiers, or remove from policies. The application detail **Permissions** tab also shows entry admission and links directly to the policy **Entries** tab. Legacy `/api/product-{applications|panels|projections}/{id}/{grants,domain-grant}` and pending-grant endpoints have been removed.
- **Supporting operations available directly via data-engine APIs**:
  1. **Create or reuse a `postType=3` policy and attach it to a role**:
     - Create a policy with `POST /post/saveOrUpdate`: `{"id":null,"postName":"Object Capability Policy","postType":3,"fullData":0,"postDesc":"Purpose","parentId":"0","sort":0}`, reading response `data` as `policyId`.
     - Read existing bindings with `POST /role/getRolePosts` (`{"id":"<roleId>"}`), merge existing `postId` values with the new `policyId`, and save via `POST /role/addRolePostRlt` (replace semantics).
  2. **Read back existing object grants on a policy**: call `POST /platform/governance/policy-configuration/objects` with `{"policyId":"<policyId>"}` to inspect the object grants currently attached to that policy.
- **Rules when configuring grants on `/permissions/policies`**:
  - `CREATE` grants for object kinds (`ACTION`, `WORKFLOW`, `AGENT`, etc.) apply at the kind level without an instance ID or data scope;
  - `EXECUTE` grants on an `ACTION` require the Action to be `PUBLISHED` and specify an execution scope (`all`, or scoped to `self_organization` / `self_subtree` / `self_descendants` / `initiated_by_self` / `assigned_to_self`). An Action appears in App Builder's `panel type` / type-table and becomes executable by roles or `ObjectForm` only after this grant is in place.

## Directory Plugin Synchronization

Applies to OntoPlato environments that have installed and registered JAR identity/directory sync plugins (`backend_data/identity-plugins/<id>/` and `backend_data/identity-plugins.yaml`). Data source connections, mapping rules, and external protocols are all encapsulated in the plugin JAR and deployment configuration; the Agent submits no external credentials and maintains no field mappings.

All interfaces are restricted to domain-free `superAdmin`, and no response echoes any plugin settings or external secrets:

- `GET /platform/identity-plugins`: list installed or registered plugins, startup load status (`READY`/`DISABLED`/`UNCONFIGURED`/`INCOMPATIBLE`/`FAILED`/`MISSING`), authorized capabilities, effective capabilities, policy summary, and the most recent sync record.
- `POST /platform/identity-plugins/{pluginId}/directory/preview`: read-only preview of the sync plan (pull a read-only snapshot and compute each domain's change plan under the unified rules, with **zero local writes**).
- `POST /platform/identity-plugins/{pluginId}/directory/sync`: run directory sync (a concurrent run for the same plugin returns HTTP `409 SYNC_ALREADY_RUNNING`).
- `GET /platform/identity-plugins/{pluginId}/directory/runs?limit=20`: query the plugin's recent preview and sync run ledger.

The target domains (`directoryPolicy.targetDomainIds`), schedule (`cron`), absence-based domain revocation (`allowDomainMembershipRevoke`), and global account deletion (`allowGlobalAccountDelete`) are all fixed by deployment-side configuration and do not accept request body overrides. Call them only when the user explicitly requests a directory sync, and run `preview` first to check the change counts, the non-blocking `orgsWithoutRoleGrants` notices, warnings, and the `skipped` list.

Response example (synthetic data):

```json
{"success":true,"code":200,"message":null,"data":{"runId":"run-...","pluginId":"corp-directory","mode":"PREVIEW","status":"SUCCESS","snapshotId":"snap-...","startedAt":"2026-12-01T10:00:00Z","finishedAt":"2026-12-01T10:00:01Z","domains":[{"domainId":"A","status":"SUCCESS","organizationsCreated":2,"accountsCreated":1,"accountsJoined":1,"membershipsChanged":3,"attributesChanged":0,"domainMembershipsRevoked":0,"orgsWithoutRoleGrants":[["New Department"]],"warnings":[],"skipped":[],"error":null}],"globalAccountsDeleted":0,"warnings":[],"skipped":[],"errorCode":null,"errorMessage":null}}
```

Rule highlights:
- **Single locking and managed scope rule**: the managed scope is defined by the snapshot's `managedScope.rootOrgPaths` (`[[]]` means the entire domain organization tree; a concrete path array means managed subtrees); locked relationships (`locked=1`) are always retained, unlocked relationships within the scope follow the snapshot, and manual organization relationships outside the scope are never touched.
- **Per-domain transaction and missing-root guard**: each target domain runs in an independent transaction; a target domain missing its root organization, or with duplicate sibling organization names, reports an error and rolls that domain back (`domains[].status="FAILED"`) while the other domains proceed as usual (overall `status="PARTIAL"`). An upstream pull failure (`502`) or snapshot validation failure (`422`) aborts immediately with zero local changes.
- **Absence-based revocation boundary**: takes effect only when the snapshot declares `absencePolicy="revoke_domain"` and the platform has `allowDomainMembershipRevoke=true`; if an absent member still has manual organization relationships outside the scope, only unlocked relationships inside the scope are removed and managed attributes are cleared, keeping the domain membership; if a locked relationship exists inside the scope, the domain membership and the locked relationship are likewise retained; the member leaves the domain only when there is no lock inside the scope and no organization relationship outside it.
- **Role grant boundary**: sync neither grants nor clears direct roles of the domain; for target organizations not yet covered by a direct or ancestor `subtree` role grant, it outputs a non-blocking notice in `orgsWithoutRoleGrants`, and domain administrators add organization grants as needed.
