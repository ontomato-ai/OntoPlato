---
name: ontomato-permission-config
description: "Manage access to enterprise ontology data through the existing user, organization, role, row/attribute policy, API Key and registered identity-plugin directory sync interfaces. Use for explicit account/access changes and permission diagnosis, or an explicitly requested run of registered directory plugin sync."
---

# Ontomato User, Organization, and Permission Management

## Ontomato: work through one ontology

Ontomato is an ontology platform: it describes a business domain and uses that shared meaning to connect data, answer questions and provide business operations.

| Concept | Meaning |
| --- | --- |
| Class and object | A class describes a business object type, such as Employee or Department. An object is one instance, identified by its primary-key value. |
| Attribute | A named property of an object, with a type and business meaning. Display names and descriptions explain a field; they do not replace its technical name. |
| Relationship | A directed business connection, such as Employee **belongs to** Department. Its meaning is distinct from how a database stores or queries it. |
| ontomap | The machine-readable definition of classes, attributes, relationships, descriptions and data mappings. It describes the data; it is not the object records themselves. |
| Business knowledge and resources | Knowledge adds terminology, rules and calculation meanings. A `vector` attribute associates text or file resources with an object for semantic retrieval and display. Each skill exposes only its documented resource operations. |
| Capabilities on the ontology | Queries and analyses use these definitions. MetricViews expose reusable queries; Actions expose defined business operations. Applications call those capabilities. Their definitions and business knowledge are managed separately from the ontomap JSON. |

Classes and attributes must map to real structures in the selected data source. With a relational source, a relationship can use matching columns through JOIN; with a graph source, it can use stored edges. A storage change does not by itself remove a business relationship. Resolve its mapping, direction and multiplicity from evidence; do not infer a valid join merely from similar column names. A bridge table or another prepared mapping may be necessary for some relationships.

Use one consistent ontology context: deployment, domain where applicable, object identities and resource references. Reuse the business intent, access and scope already established in the session. Resolve technical facts, such as JOIN columns and existing grant sources, through commands, authorized data tools and bundled references. Ask only for missing business decisions or access that those tools cannot supply; do not ask a nontechnical user to guess technical facts. If a required capability is unavailable, explain the missing prerequisite and affected business task while preserving the requested outcome.

The skills cover different tasks on this same platform: `ontomato-ontomap-builder` maintains definitions and mappings; `ontology-query` queries them and `data-retrieval` delivers datasets; `ontomato-analyst` connects to the platform from outside the product; `ontomato-app-builder` builds applications on their capabilities. Adapter development and enterprise permission management support this platform at their own boundaries. These names explain the roles, not dependencies on other installed skills. Keep this package's files together; its local references travel with it.

## This skill’s role

Manage who can access an enterprise ontology context and which functions, attributes and object rows they may use. These are access rules over ontology data, not business relationships to add to the ontomap. Read class/attribute names from the deployed metadata and identities from the management APIs. This package provides complete HTTP contracts in its local references, not an `ontomato.mjs` CLI; use an available HTTP client with the authorized identity. No product checkout is needed.

This package applies to enterprise APIs with member protection locks, organization-shared relative scopes, position deletion alongside its own grants, and identity-plugin directory synchronization (`identity-plugins`). Match the target deployment to the response contracts below; no product source is required. External authentication and roster synchronization are integrated uniformly through out-of-process identity plugins registered in the deployment; legacy deployments use their corresponding material packages.

Invoke existing underlying APIs according to user requirements, and read back to verify after saving. External system data retrieval, field mapping, and when position transfers or departures occur are provided by the integrating party; this Skill does not infer deletions based on absence from lists, nor does it establish separate identity mappings, supervisor trees, or synchronization systems.

APIs and request examples are in [API Reference](references/api.md); administrator-facing guides [Permission Architecture Configuration Guide](references/permission-guide.md) and [User Attribute Row Permission Operations Manual](references/user-attribute-row-permissions.md) reside in the same directory—read relevant sections according to the current task. This version uses organization grant lists and general batch APIs. Check only task-relevant entry points: organization snapshots should contain `grantScopes` and member rows must include `locked` (0/1, assignments regardless of source); parameter catalogs should contain objects with `reference/type`. When new interfaces are not supported, explain version discrepancies rather than automatically falling back to legacy write entry points with differing semantics.

## Preparation and Identity

Access rules use current ontomap class/attribute names and object-row conditions; they do not define or modify business relationships. Read metadata and effective permissions through the bundled API contracts, then map the user’s “who may see or do what” intent to the existing rules. After a model rename, inspect affected references rather than broaden access to hide a mismatch.

Follow the provided environment, administrative credentials, target domain, and operation scope; only ask about missing elements that affect execution. Intra-domain operations use current domain credentials; global account activation/deactivation/deletion requires domain-free `superAdmin`. Read the current identity first; do not switch domains via the request body, and do not escalate privileges automatically.

General management commands identify accounts precisely via `loginCode` or stable `userId`; the Agent does not guess accounts by identical names. Registered directory sync plugins locate and write accounts under the unified snapshot contract (members always use `loginCode`; only `globalDepartures` allows a strictly unique `userName`). Organizations and positions use server-side IDs; verify full organization paths when names duplicate. Account profiles are global; members, organization grants, permission attributes, and Keys are managed per domain.

## Users and Credentials

Batch account profiles invoke `POST /user/importUserBatch`, where single and multiple inputs share the same format: create new or reuse existing accounts by `loginCode`, and enroll them into the current domain. Submit only profile fields to update in this run; omitted fields are retained, and optional fields can be cleared with `""`. This entry point does not modify existing roles, organizations, positions, permission attributes, or passwords. New accounts have no default local password; invoke existing password reset endpoints explicitly when required.

Save results provide each account's `userId`, whether newly created (`created`), and whether newly joined (`joined`); continue explicit organization operations using these IDs. A single batch request succeeds or fails as a whole, with no staging or secondary commit; multiple independent API calls do not constitute an automatic rollback transaction.

Batch Keys invoke `POST /user/issueApiKeyBatch`. By default, `regenerate:false` issues Keys only to members without Keys; use `true` only when the current request explicitly requires key replacement. Plaintext is returned only upon issuance—save the result to a delivery file: prioritize the user-specified path, otherwise generate a file readable only by the current user in a non-public output directory for the current task and report its location; do not ask again due to a missing filename, and never expand credentials in conversation, logs, or repositories; skipping existing Keys does not equal obtaining their plaintext. When responses are lost, do not blindly re-issue; read back the status first and clarify that explicit re-issuance is required to obtain new plaintext. Sending credentials to others must be part of an explicit user-requested distribution action.

Global activation/deactivation calling `setGlobalUserEnabled` must explicitly submit a JSON boolean `enabled`. Deactivation retains organization and credential records; re-enabling restores unexpired and unrevoked credentials; permanent Key revocation uses the `revoke` endpoint. Global `searchGlobalAccounts` reads back `enabled` and domain membership; whether organizational affiliation and position assignments are retained must be verified under valid credentials for the corresponding domain by comparing `/organization/snapshot` before and after operations, and cannot be inferred from global domain lists.

## Organizational Structure, Members, and Position Assignments

Maintain organizational structure after reading `/organization/snapshot`. Reuse existing organization IDs; additions, renames, moves, and deletions express explicit user actions and are not merged/deleted based on identical hierarchy names or missing rows in source tables.

Joining/removing from an organization uses `{userId,orgId}`; there is no primary/concurrent distinction, and one person can belong to multiple organizations. Newly added relationships are unlocked by default; duplicate joins do not alter existing locks or assignments. For supplementary relationships that must be retained long term, call `membership/lock` to explicitly lock them according to user requirements. Ordinary removal of locked relationships will fail; unlock first only when the user explicitly requests removing protection; do not unlock automatically just to make batch operations succeed. Actual removal and revocation of all position assignments in that organization complete atomically. Deleting an entire organization, removing from a domain, deleting a domain, or deleting a global account are lifecycle cleanups and are not blocked by member locks. Confirm the user belongs to the position's organization before assigning positions.

`/organization/position/state/save` saves complete position profiles and the `assigneeIds` assignee set; read snapshot first and retain individuals not requested to change. Position assignments are maintained entirely manually; an empty array clears assignments. Assignees must already belong to this organization; assigning or revoking positions does not change membership or locks; assignments are retained as long as membership remains valid. Positions themselves do not store roles or rollup toggle flags.

When an integrating party provides the complete organizational affiliations of certain personnel, use [Complete Organization Membership Replacement](references/api.md#complete-organization-membership-replacement) to atomically save the complete set for these individuals in a single request, leaving unprovided individuals untouched. Read snapshot first and retain relationships not requested to be removed; omitting locked relationships causes rejection of the entire batch and cannot be bypassed by auto-unlocking. Source read failures, absences, or incompleteness cannot be converted to empty sets for clearing; which relationships should be updated is determined by the integrating party.

## Directory Plugin Synchronization

Read [Directory Plugin Synchronization Interface](references/api.md#directory-plugin-synchronization) only when the user explicitly requests viewing or triggering synchronization of registered identity/directory plugins. All interfaces are restricted to domain-free `superAdmin`; the target domain list, absence-based domain revocation (`allowDomainMembershipRevoke`) and global account deletion (`allowGlobalAccountDelete`) are all fixed on the deployment side by `backend_data/identity-plugins.yaml`, and request bodies cannot override them; ordinary import/organization modification requests must not be expanded into a directory sync.

Before triggering a formal sync, **prefer to call the read-only preview first** `POST /platform/identity-plugins/{pluginId}/directory/preview` to check the per-domain change counts, the `orgsWithoutRoleGrants` notice, warnings and the `skipped` list, then call `POST /platform/identity-plugins/{pluginId}/directory/sync` after explicit user confirmation. When the call fails or some domains fail (`status="FAILED"|"PARTIAL"`), report each domain's status and the `skipped` details truthfully; do not interpret partial success as complete success, and do not broaden permissions for skipped personnel. Directory sync follows a single rule: locked relationships (`locked=1`) are always retained, unlocked relationships within the managed scope (`managedScope.rootOrgPaths`) follow the snapshot, and manual organization relationships outside the scope are never touched; a target domain missing its root organization reports an error and rolls back per domain—no root is created silently—and direct roles of the domain are not cleared automatically.

## Organization Grants

Configure a grant's recipient, existing roles, and shared organization data scopes within the organizational context. Roles provide the recipient's own functional, field, and base row permissions; shared scopes only add data rows from organizational sources; roles can be empty, and manager existing roles are not copied.

Use the complete command `/organization/grant/save`: `original` is `null` for creation; when editing, fill in the original grant's complete `{grantType,sourceId}`; both `roleIds` and `scopes` are complete sets. Read the original grant first and retain unrequested portions. Each recipient has one grant; edit if already existing; deletion uses `grant/delete` instead of simulating deletion with empty content.

Recipients can be direct members of the organization, members including sub-organizations, or position assignees. Shared scopes can combine current-domain organizations (explicitly specifying whether sub-organizations are included), positions, and designated members; designated members must carry their organizational context and do not bring in their other organizational or direct personal grants. References to organizations/positions change dynamically with current personnel without needing to copy personnel rosters. Existing designated member scopes who have left the organization can be retained but remain temporarily inactive, restoring upon re-entry; permanent cancellation requires explicit deletion of that scope.

All sources take the union. If a VP should only view East China while a shared grant gives direct sales department members all data, the recipient of that shared broad grant must be modified according to explicit user requirements; adding a narrow position scope will not restrict it. Do not add position priorities, personal "do not inherit" toggles, or separate permission trees.

## User Attributes and Row Conditions

Existing account fields are referenced directly using `account` from the parameter catalog; additional business values are saved as a domain user attribute array by calling `/user/importPermissionAttributes`. Submit only attribute keys to change; unsubmitted keys are retained, and `[]` clears the key; do not maintain individual attributes via the full account save endpoint.

Write standard JSON DSL according to [API Reference](references/api.md#saving-row-and-column-rules), where fixed conditions and multiple `{{account.…}}` and `{{principal.…}}` parameters can be combined. The catalog provides reference syntax and single-value/array types; use them as-is without hardcoding someone's parameter values. Arrays are used for conditions accepting arrays and are not concatenated into strings.

Missing values are evaluated as unknown comparisons: other explicitly valid branches in an `or` remain effective, `and` does not hold, and `not` does not permit access due to missing values. Roster strings match full names and cannot use `%name%` to let "Zhang San" match "Zhang Sanfeng"; the reference contains a four-branch exact roster syntax. Shared data binds the entire condition per covered member before merging, does not mix parameters from different individuals, and does not propagate their functions, fields, personal special approvals, or out-of-scope sources.

Roles and policies are still maintained via original endpoints. Associated APIs with "add" in their names may also replace complete sets—read corresponding semantics first; check affected targets before modifying shared policies, and never delete conditions, grant administrator roles, or grant all data just to make queries succeed.

## Verification and Delivery

After each write, read the actual account, organization, or grant state, and then verify individual, shared, and final permissions and sources using `/user/getEffectivePermissions`. Note that other all-row grants are not narrowed by new narrow scopes; do not calculate another set of final permissions inside the Agent.

HTTP non-2xx or response `success:false` indicates failure. Halt subsequent writes dependent on failed results and report actions that actually succeeded; read back before retrying, do not treat timeouts as unwritten, and do not automatically broaden permissions to patch errors.

When valid credentials and query authorization of target ordinary members are available, verify from actual query entry points; otherwise, explicitly state that only configuration read-back and effective permission verification were completed. Deliver changed objects, results, credential file locations, and unfinished items; do not output passwords or tokens, and do not send messages on behalf of the user.
