---
name: ontoplato-permission
description: "Manage OntoPlato domain access control and identity governance: organization tree, members and protection locks, positions, roles, three policy types (management ops / business data / entrypoints & objects), org grants, user-attribute row permissions, batch API Keys, and registered identity-plugin directory preview and sync."
---

# Permission

## Work through one ontology

OntoPlato is an ontology platform: it describes a business domain and uses that shared meaning to connect data, answer questions, and provide business operations. This skill manages who can enter an OntoPlato ontology context and which management operations, entrypoints/objects, attribute columns, and data rows they may access. These are access rules layered over ontology data, not business relationships to add to the ontomap.

- Ontology modeling and business data writes: `ontoplato-model-builder`;
- Workflow orchestration and step-authorization hooks: `ontoplato-workflow-admin`;
- Cross-domain configuration migration: `ontoplato-domain-config`.

This package ships complete HTTP contracts in local references (no standalone CLI script; call with an available HTTP client and authorized identity—no product checkout needed):

- [API Reference](references/api.md): full HTTP endpoints, authentication, and request examples;
- [Permission Architecture Configuration Guide](references/permission-guide.md): administrator guide for organizations, positions, grants, and batch API Keys;
- [User Attribute Row Permission Operations Manual](references/user-attribute-row-permissions.md): dynamic parameter row conditions and troubleshooting.

All HTTP paths route through the platform frontend base URL: `<envUrl>/api/data-query<path>`. Verify task-relevant response contracts against the target deployment: organization snapshots include `grantScopes` and member rows include `locked` (`0`/`1`, no primary/secondary distinction), and parameter-catalog `account` entries carry `reference`/`type`. External authentication and directory synchronization integrate uniformly through JAR identity plugins installed in `backend_data/identity-plugins/<id>/` and registered in `backend_data/identity-plugins.yaml`.

## Permission model overview

```text
Organization Unit (sys_org_unit: one tree per domain, single root)
  ├── Memberships (sys_org_membership: userId ↔ orgId, flat multi-org, lockable)
  ├── Positions (sys_org_position: belongs to an org; assigneeIds required and must be org members)
  └── Organization Grants (sys_org_role_grant)
        recipient = organization | subtree | position
        roleIds   = effective roles granted
        scopes    = shared org data scopes (organization / subtree / position / member / self_*)

Role (sys_role)
  ├── Direct Members (sys_role_user_rlt)
  └── Bound Policies (sys_role_post_rlt)

Permission Policies (sys_post / PolicyTypes)
  ├── Interface Permission Policy (postType=1): per-function-group READ / CHANGE grants (CHANGE satisfies READ on mixed groups)
  ├── Business Data Policy (postType=2): sys_data_permission row (dataType=1) & field (dataType=2) rules; fullData=1 grants all business data
  └── Entrypoint & Object Policy (postType=3): concrete entrypoints plus associated panels, projections, components, agents, Actions, and metrics
```

Key hard constraints:

- **One organization tree per domain**: the first unit is the root; a second unit with empty `parentId` is rejected. `unit/save` ignores client-supplied `code` and generates `org-<uuid>`—never use `code` as a business key.
- **Role types and required fields**: `roleName` is unique per domain (and serves as `roleCode` in workflow steps). Use `roleType=0` for normal business roles; `roleType=1` is an administrative role (domain admins hold all management operations by distribution rule—never casually create `roleType=1`). Always supply `roleDesc` on `role/save`.
- **Association APIs use full-set replace semantics**: `addRoleUserRlt`, `addRolePostRlt`, and management-operation binding replace the entire set—always read existing bindings first and submit the complete union so existing grants are not dropped.
- **All sources union together**: adding a narrow rule never narrows a broader all-row grant from another source. Deleting units, positions, or grants checks references—remove children, members, and grants first.

## Preparation and identity

Authorization references class names, attribute names, and row conditions from the live ontomap without altering business relationships. Inspect metadata and effective permissions first, then map business intent to existing rules; check references after model renames without widening grants to hide mismatches.

Intra-domain operations use current-domain admin credentials (`tk` header, obtained either from an existing valid token or by calling `GET /sso/publicKey`, encrypting `loginCode` and `password` with RSA PKCS#1 v1.5, and posting to `POST /sso/doLogin`). Domain-free `superAdmin` is required for global account enable/disable/delete and directory plugin sync. Call `GET /user/getCur` first to confirm identity and domain—never attempt to switch domains via request body or self-escalate privileges.

Identify accounts precisely by `loginCode` or stable `userId` (never guess by duplicate display name); identify organizations and positions by server ID and verify full org paths when names collide. Account profiles are global; memberships, org grants, permission attributes, and API Keys are domain-scoped.

## Users and API Keys

- **Batch user profiles (`POST /user/importUserBatch`)**: reuses or pre-creates accounts by `loginCode` and joins them to the current domain. Updates only explicitly supplied profile fields (omitted fields stay unchanged; `""` clears optional fields) without touching passwords, roles, organizations, positions, or permission attributes. New accounts have no default local password; use the explicit password-reset API when needed. Each batch succeeds or fails atomically.
- **Member self-service API Keys**: each member can hold several Keys per domain and creates or deletes them from the account menu (bottom-left avatar → API Key); a Key acts with that member's identity and permissions in the domain. Creating and deleting accept only an interactive login—API Key sessions and agent executions are refused—so getting a Key for someone else goes through the batch issuance below.
- **Batch API Key issuance (`POST /user/issueApiKeyBatch`)**: accepts only the administrator's interactive login (the `tk` login token); calls made with an API Key or on behalf of an agent are refused (403); the server names the issued Keys "Issued by administrator"; defaults to `regenerate: false` (issues one Key only to members without any Key); pass `true` only when explicitly asked to rotate keys (revokes all of the member's existing Keys, then issues one new Key). Plaintext keys are returned once—save them to the requested output path or a private restricted-permission file and report its location without printing credentials in chat, logs, or repositories. If a response is lost, read back status first rather than blindly re-issuing.
- **Global enable/disable and deletion**: requires domain-free `superAdmin` (`setGlobalUserEnabled` with an explicit JSON boolean `enabled`, or global delete). Disabling preserves org memberships and credential records so re-enabling restores unexpired, unrevoked credentials; to revoke all of a member's Keys in the domain use `POST /user/revokeApiKey`.

## Organization tree, members, positions, and org grants

1. **Units and memberships**: read `GET /organization/snapshot` first. One user may belong to multiple organizations equally (`{userId, orgId}`) with no primary/secondary distinction. New memberships are unlocked by default; call `membership/lock` when a long-term affiliation must be protected. Ordinary removal fails on locked memberships—never auto-unlock to force a batch through. Removing a member atomically revokes their positions in that organization. To replace a user's full org set atomically, use [Complete Organization Membership Replacement](references/api.md#complete-organization-membership-replacement); omitting a locked membership rejects the entire batch.
2. **Positions (`/organization/position/state/save`)**: `assigneeIds` is required (empty array clears assignees; missing field errors), and assignees must already belong to that organization. Read the snapshot first to preserve untouched assignees; positions themselves hold neither roles nor rollup switches.
3. **Organization grants (`/organization/grant/save`)**: grants roles and shared organizational data scopes to direct org members (`organization`), org + descendant members (`subtree`), or position holders (`position`). Set `original: null` on create and supply the existing `{grantType, sourceId}` on edit; `roleIds` and `scopes` are full sets. Delete with `grant/delete` rather than saving empty sets.
   - `scopes` can combine `organization`, `subtree`, `position`, `member` (must include owning org context; never brings in personal exceptions or other orgs), and relative scopes `self_organization` / `self_subtree` / `self_descendants` (resolved per recipient's base organization without `targetId`/`userId`).
   - When an individual should only see a subset of subordinates, narrow the broad shared grant per user instruction rather than stacking a narrow position grant on top.

## Policies and user-attribute row permissions

- **Interface permission policies (`postType=1`)**: read the owner-declared function group catalog first (`GET /platform/governance/policy-configuration/management-catalog`) and update bound `{groupId, access}` (`READ` / `CHANGE`) grants using full-set replace semantics.
- **Business data policies (`postType=2`)**: row rules (`dataType=1`) and column rules (`dataType=2`: `0` hidden / `1` visible / `2` group-only) store `permission` as a stringified JSON payload; see [API Reference](references/api.md#saving-row-and-column-rules).
- **Entrypoint & object policies (`postType=3`)**: managed through two tabs (**Entries** and **Objects**) in policy detail covering entrypoints, all governed object kinds (panels, projections, base components, applications, agents, metrics, read functions, write functions, actions, workflows, and task triggers), creatable object kinds (`CREATE`), and execution scopes (`EXECUTE`) for published Actions. Object tiers expand along a ladder (panels/projections/components/metrics/read functions/triggers: Use → Edit; agents: Use → View → Edit; applications/workflows/write functions: Edit only; actions: independent Execute (scope) and Edit). Changing grants requires human confirmation and goes through `/permissions/policies` or each object detail page's unified **Permissions** tab (`permissionPolicies.changeObjectPermission`, paired with `ontoplato-page-operator` inside platform conversations)—no direct data-engine write endpoint is exposed; see [API Reference](references/api.md#managing-entrypoint-and-object-policies-posttype3).
- **User-attribute row permissions**: reference existing account fields with `{{account.*}}`; store domain-specific business values as user attribute arrays via `POST /user/importPermissionAttributes` (submit changed keys only; `[]` clears; never maintain single attributes through the full account save endpoint). Use exact catalog references and single-value vs. array types without hardcoding personal values. Missing values evaluate as unknown (`or` keeps other true branches, `and` fails, `not` never permits on missing values). Match delimited name lists with the four-branch exact-name pattern instead of `%name%` substring wildcards. Shared org data evaluates each covered member's complete condition separately before unioning without cross-mixing parameters. When the mapping already lives in an ontology class (for example, employee number by enterprise WeChat account in an employee class), define a derived attribute (`POST /user/savePermissionAttributeSource`) that the platform reads per account instead of importing a copy; one attribute name cannot be both derived and stored.

## External identity-plugin directory synchronization

Invoke [Directory Plugin Synchronization](references/api.md#directory-plugin-synchronization) only when the user explicitly requests inspecting or triggering a registered identity/directory plugin (domain-free `superAdmin` only). Target domains, schedules, `allowDomainMembershipRevoke`, and `allowGlobalAccountDelete` are fixed in deployment config `backend_data/identity-plugins.yaml` and cannot be overridden via request bodies; never expand a routine import into a directory sync.

Standard sequence before syncing:

1. Check `GET /platform/identity-plugins` for plugin health and policy summary;
2. **Run read-only preview first**: `POST /platform/identity-plugins/{pluginId}/directory/preview` to verify per-domain change counts, `orgsWithoutRoleGrants` notices, warnings, and `skipped` entries;
3. After explicit user confirmation, invoke `POST /platform/identity-plugins/{pluginId}/directory/sync` (concurrent runs return HTTP `409 SYNC_ALREADY_RUNNING`);
4. Report exact per-domain status (`SUCCESS` / `PARTIAL` / `FAILED`) and `skipped` items truthfully—never report partial success as full success or grant broad fallback access for skipped users.

Unified sync rule: locked memberships (`locked=1`) are always preserved; unlocked memberships inside `managedScope.rootOrgPaths` follow the snapshot; manual memberships outside managed scope stay untouched; domains missing a root unit fail and roll back per domain without silently creating a root or clearing direct domain roles.

## Verification and delivery

After every write, read back live account, organization, or grant state, then call `POST /user/getEffectivePermissions` to inspect individual, shared-org, and effective data permissions plus their sources (check `fullData` and `fullRowPermissions` together; never compute final permissions in the Agent instead of reading the server view).

Any non-2xx HTTP status or `success: false` response is a failure: halt dependent writes immediately, report already-succeeded changes, read back before retrying, and never escalate privileges to work around errors. When valid credentials for a target regular member are available, verify via their live query entrypoint; otherwise explicitly state that only configuration read-back and effective permission views were verified. Deliver modified targets, verification results, credential file paths, and open items without exposing passwords or tokens.
