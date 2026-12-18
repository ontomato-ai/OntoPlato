---
name: ontoplato-permission
description: "Diagnose and configure who can see, use, and change what in an OntoPlato domain: use when the user asks \"why can't I see this data or page\", \"why can't I save or run this\", \"give or remove access for a member, department, or position\", or \"let them see only their department's data\". Covers the organization tree, members, positions, roles, permission policies, org grants, data rows limited by user attributes, batch API Key issuance, and registered identity-plugin directory preview and sync. Use ontoplato-model-builder to change the business model, ontoplato-workflow-admin to change workflow approvers, and ontoplato-domain-config to copy configuration across domains."
---

# Permission

## Scope and hand-offs

This skill maintains the domain's access rules: who can enter which pages and applications, use which management operations and objects, and see which data columns and rows. These rules sit on top of the business model and never change business relationships.

- Business modeling and business data writes: `ontoplato-model-builder`;
- Workflow step approvers and assignees: `ontoplato-workflow-admin`; handling work items: `ontoplato-workflow-operator`;
- An agent's audience and automation identity: `ontoplato-agent-builder`;
- Cross-domain configuration migration: `ontoplato-domain-config`.

Use the bundled commands below for Action grants and interface permissions. Consult the relevant references for other tasks.

- [API Reference](references/api.md): full HTTP endpoints, authentication, and request examples;
- [Permission Architecture Configuration Guide](references/permission-guide.md): administrator guide for organizations, positions, grants, and batch API Keys;
- [User Attribute Row Permission Operations Manual](references/user-attribute-row-permissions.md): dynamic parameter row conditions and troubleshooting.

Ask only about unresolved business choices that affect the outcome. For a status question or "why can't I see it", diagnose read-only: use `inspect` for Actions, effective permissions for data rows and columns (see [Verification and delivery](#verification-and-delivery)), and the relevant policies and object co-authors for pages or objects. When the requested change, audience and scope are clear, act directly without asking the user to choose a policy type, reconfirm steps or submit a form.

## Apply Action and interface grants

Distinguish standalone Actions from workflow tasks. A workflow step and its assigned principal govern a work item. Use `ontoplato-workflow-admin` or `ontoplato-workflow-operator` for those requests. Do not grant standalone execution to fix an inbox task.

Run `node <this-skill>/scripts/permission.mjs` with the current run identity. Outside the platform use `ONTOMATO_URL` and either `ONTOMATO_TK` or `ONTOMATO_API_KEY`. Roles, policies and Actions accept exact names or IDs.

**Choose by intent. The examples below are independent.** Use `inspect` for a read-only inquiry, `grant` to add or `revoke` to remove. Each write command locates the target, reads existing grants, changes only the requested item and reads back the result. Run it once when the inputs are known. Look up only missing information with `actions` for an Action name, `fields` for a field name or `operations` for an operation ID.

```sh
node <this-skill>/scripts/permission.mjs actions "Approve order"
node <this-skill>/scripts/permission.mjs fields --action "Approve order"
node <this-skill>/scripts/permission.mjs inspect --role "Sales managers" --action "Approve order"
node <this-skill>/scripts/permission.mjs grant --role "Sales managers" --action "Approve order" --scope self_organization --field department
node <this-skill>/scripts/permission.mjs revoke --policy "Order maintenance" --action "Approve order" --edit
node <this-skill>/scripts/permission.mjs operations "workflow"
node <this-skill>/scripts/permission.mjs grant --role "Workflow designers" --operation workflow.save
```

- Use `--role` for a single role. The script reads role and domain sources, creates and binds a dedicated policy when needed and revokes only from dedicated policies. Use `--policy` only for a requested change to that policy, which affects every linked role. Reserve `--everyone` for an explicit domain-wide audience. Pass `--operation "*"` to toggle the all-management-operations wildcard, or `--action "*"` for wildcard action execution (`--scope all` only) or wildcard action edit (`--edit`). Revoking a concrete operation or Action removes only its raw exact row and never alters or clears a `*` wildcard; when an active wildcard still covers the target, the receipt returns `stillEffective: true` with `wildcardNotice`—pass `--operation "*"` or `--action "*"` explicitly to revoke the wildcard.
- Use `--scope` for execution or `--edit` for editing. Use `all` only for explicit access to all records. For `self_organization`, `self_subtree`, `self_descendants`, `initiated_by_self` or `assigned_to_self`, look up the target field with `fields`. A role may apply through multiple organizations. Ask only if the business meaning of the field remains ambiguous.
- **Use the receipt to report the change**. `changedPolicies` lists the policies modified. An empty list means nothing changed. The `sources` for the selected audience include linked roles (`audience`), the domain-wide flag (`domainWide`), execution scopes (`scopes`) and edit access (`edit`). Role results include shared and domain-wide sources. See `fixedAccess` for administrator privileges.
- Grants combine across sources. If any source still grants `all`, adding or removing a department scope cannot narrow that execution grant. Report only the scope established by these grants. It does not guarantee a business operation will succeed. For policy configuration alone, skip custom HTTP calls, domain membership scans and business data queries. Seek further evidence only when asked to verify specific users or data.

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
  ├── Interface permissions (postType=1): individual management operations, or all-operations wildcard (operation_id='*' / allManagementOperations=true)
  ├── Business Data Policy (postType=2): sys_data_permission row (dataType=1) & field (dataType=2) rules, or all-business-data wildcard (fullData=1, including future classes)
  └── Entry and object permissions (postType=3): concrete entry/object grants, or wildcards (ENTRY:*, ENTRY:<appId>/*, and <KIND>:*)
```

Key hard constraints:

- **One organization tree per domain**: the first unit is the root; a second unit with empty `parentId` is rejected. `unit/save` ignores client-supplied `code` and generates `org-<uuid>`—never use `code` as a business key.
- **Roles** — The domain-unique `roleName` doubles as the workflow step’s `roleCode`. Use `roleType=0` for ordinary roles and include `roleDesc` when saving. Administrative roles (`roleType=1`) have all interface permissions. Never grant one to satisfy a narrow request.
- **Set replacement** — Role members, management operations and each submitted object grant field replace their respective sets. Read the existing set and apply only the requested additions or removals.
- **All sources union together**: adding a narrow rule never narrows a broader all-row grant from another source. Deleting units, positions, or grants checks references—remove children, members, and grants first.

## Preparation and identity

Authorization references class names, attribute names, and row conditions from the live business model (ontomap) without altering business relationships. Inspect metadata and effective permissions first, then map business intent to existing rules; check references after model renames without widening grants to hide mismatches.

For manual HTTP requests follow [Connection and Identity](references/api.md#connection-and-identity) and call `GET /user/getCur` to check the identity and domain. In a platform run use its existing identity without asking for login credentials. Global account activation, deactivation, deletion and directory sync require a domain-free `superAdmin`.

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

- **Creating or saving definitions** — Select operation IDs in an [interface permission policy](references/api.md#interface-permissions). Editing an existing object also requires edit permission on that object.
- **Object coauthors vs. policy `EDIT` (prefer coauthors)** — All 11 saveable object kinds (applications, panels, projections, base components, agents, metric views, read functions, write functions, actions, workflows, and task triggers) support dual-track edit access via **object coauthors** and **policy `EDIT`**. **Do NOT grant object `EDIT` through permission policies unless necessary** (for example, a cross-object super-admin policy). For everyday collaboration or ownership handover (including application handover), add coauthors on the object's **Permissions** tab or via `POST /platform/object-coauthors` (the creator stays immutable; anyone with the kind's save permission and current edit access can manage coauthors without policy-management permissions). App-owned panels and projections inherit their owning application's authors at read time without granting edit access to referenced external panels.
- **Wildcard switches and domain defaults across all three policy types**:
  - **Interface permissions (`postType=1`)**: `/allManagementOperations: true` stores `operation_id = '*'` and covers all registered and future management operations in the domain (never granting administrator identity, super-admin access, or cross-domain access); turning it off saves the exact submitted operation list without secretly restoring prior selections.
  - **Business data (`postType=2`)**: `/fullData: true` sets `full_data = 1` and clears stale per-class rows, granting all rows and columns of all current and future data classes; turning it off opens per-class configuration.
  - **Entries and objects (`postType=3`)**: entries accept `"*"` (all application entries, including future applications) and `"<appId>/*"` (all entries of that application, including future entries); every object kind accepts `targetKey = "*"` under that kind's and policy's existing tier restrictions (for example, the reserved Everyone-in-domain policy allows only `USE`, never `VIEW` or `EDIT`; Action wildcards separate Execute-all-data from Edit-all). Unpublished drafts remain author/coauthor-private, built-in products never receive `EDIT` via wildcard, and entry wildcards never bypass `PANEL:USE`, action execution, or business-data row/column checks.
  - **New-domain defaults**: the built-in domain `admin` role defaults to full wildcards across all three policy types; the regular `user` role and reserved `domain_member` role receive **no wildcards by default**.
- **Target existence and kind validation**: when saving or importing entry and object grants, the authorization owner validates that every added or changed target is registered in the current domain and matches the declared read/write function kind (`READ_FUNCTION` vs. `WRITE_FUNCTION`); removing previously dangling entries remains allowed.
- **Business data policies (`postType=2`)**: row rules (`dataType=1`) and column rules (`dataType=2`: `0` hidden / `1` visible / `2` group-only) store `permission` as a stringified JSON payload; see [API Reference](references/api.md#saving-row-and-column-rules).
- **Opening pages and using or editing specific objects** — Use the commands above for Actions. See [Entry and object permissions](references/api.md#entry-and-object-permissions) for other objects and entries. When a page operation is needed, let the platform apply the session’s confirmation setting. Follow `ontoplato-page-operator` on `awaiting_confirmation`.
- **User-attribute row permissions**: reference existing account fields with `{{account.*}}`; store domain-specific business values as user attribute arrays via `POST /user/importPermissionAttributes` (submit changed keys only; `[]` clears; never maintain single attributes through the full account save endpoint). Use exact catalog references and single-value vs. array types without hardcoding personal values. Missing values evaluate as unknown (`or` keeps other true branches, `and` fails, `not` never permits on missing values). Match delimited name lists with the four-branch exact-name pattern instead of `%name%` substring wildcards. Shared org data evaluates each covered member's complete condition separately before unioning without cross-mixing parameters. When the mapping already lives in an ontology class (for example, employee number by enterprise WeChat account in an employee class), define a derived attribute (`POST /user/savePermissionAttributeSource`) that the platform reads per account instead of importing a copy; one attribute name cannot be both derived and stored.

## External identity-plugin directory synchronization

Invoke [Directory Plugin Synchronization](references/api.md#directory-plugin-synchronization) only when the user explicitly requests inspecting or triggering a registered identity/directory plugin (domain-free `superAdmin` only). Target domains, schedules, `allowDomainMembershipRevoke`, and `allowGlobalAccountDelete` are fixed in deployment config `backend_data/identity-plugins.yaml` and cannot be overridden via request bodies; never expand a routine import into a directory sync.

Standard sequence before syncing:

1. Check `GET /platform/identity-plugins` for plugin health and policy summary;
2. **Run read-only preview first**: `POST /platform/identity-plugins/{pluginId}/directory/preview` to verify per-domain change counts, `orgsWithoutRoleGrants` notices, warnings, and `skipped` entries;
3. If the user requested an actual sync, invoke `POST /platform/identity-plugins/{pluginId}/directory/sync` (concurrent runs return `409 SYNC_ALREADY_RUNNING`). If the preview shows changes beyond the request, explain the impact and clarify the scope first.
4. Report exact per-domain status (`SUCCESS` / `PARTIAL` / `FAILED`) and `skipped` items truthfully—never report partial success as full success or grant broad fallback access for skipped users.

Unified sync rule: locked memberships (`locked=1`) are always preserved; unlocked memberships inside `managedScope.rootOrgPaths` follow the snapshot; manual memberships outside managed scope stay untouched; domains missing a root unit fail and roll back per domain without silently creating a root or clearing direct domain roles.

## Verification and delivery

Use the bundled command’s receipt. For manual API calls, read back the grants and associations that changed. For row and column access, also call `POST /user/getEffectivePermissions` to verify individual, shared and effective data permissions and their sources. Check both `fullData` and `fullRowPermissions`.

Treat a non-2xx response, `success: false` or a refused operation as a failure. Stop dependent writes, report completed changes and the reason for refusal, and never escalate privileges, switch identity, or widen grants. Report credential file locations only, never plaintext passwords or tokens.

### Read a refusal and point to the right person

Interpret any 403 on the platform by its reason code and parameters (such as the operation name, object kind, and verb); other skills follow this guidance too:

- **Missing edit access to a specific object** (`OBJECT_FORBIDDEN` with an edit verb), or **viewing or editing someone else's private draft** (`PRIVATE_DRAFT`): ask the object's author or an existing co-author to add the user as a co-author; the domain administrator changes a policy only when a role must maintain the whole object kind.
- **Executing an unpublished action for real** (also returns `PRIVATE_DRAFT`): an unpublished action cannot run in the live environment, even for a co-author. Its author must pass a trial run and publish it before it can be executed.
- **Missing a management operation** (`MANAGEMENT_FORBIDDEN`, such as saving a kind of definition), **an application entry** (`ENTRY_FORBIDDEN`), **use of an object or application** (`OBJECT_FORBIDDEN` for use or view, `PRODUCT_FORBIDDEN`), or **business data row or column access**: ask the domain administrator. If the current user can manage permissions, handle it directly with this skill.
- State the steps already completed, the blocked step, the specific missing permission, and whom to ask. Do not guess what the response does not say, and never reveal resource names, paths, member identities, or fields hidden by the missing access. A permission refusal is not a platform defect and is not product feedback.

**Reporting to users** — Briefly explain in plain language whose access changed, what they gained or lost, the scope and what remains. Omit permission and reason codes, policy types, internal table and field names (such as `sys_org_unit` or `postType`), endpoints, internal IDs and procedural details unless requested. Limit claims to what you verified. A single policy tells you only its own effect. Members may have other grants. For example, “I added access to the product catalog to the Store Staff policy. No roles use this policy yet, so nobody gained access from this change.”
