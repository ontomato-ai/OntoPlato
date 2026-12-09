# Permission Architecture Configuration Guide

This manual applies to new versions providing the "Organization Grants" list, memberships in multiple organizations without a primary/secondary distinction, and general user batch interfaces. It covers member protection locks, organization-shared relative scopes, and public/position permissions. Available APIs and page features are determined by the target deployment. Legacy deployments continue to use materials provided with their respective versions.

Batch operations are executed via the companion [Management Skill](../SKILL.md) or APIs. General interfaces are provided for integrating parties to operate against explicit rosters.

## 1. Select the Target Domain First

An account can join multiple domains and can also join multiple organizations within the same domain. Account profiles and passwords are shared globally; organizations, roles, permission attributes, and API Keys are managed per domain.

Administrators must confirm the current domain first. Querying members, organizations, and grants strictly adheres to the domain in the current login credentials.

## 2. Prepare or Batch-Maintain Accounts

Rosters use the existing login username `loginCode`, which is the account entered during user login. Real name, mobile number, email, etc., are profile fields—do not guess or merge accounts based on Chinese names.

Provide the following roster to the Agent along with the target environment and domain to invoke the batch user interface:

```json
[
  {"loginCode":"zhangsan","userName":"Zhang San","email":"zhangsan@corp.example"},
  {"loginCode":"lisi","userName":"Li Si"}
]
```

- Existing accounts are reused directly; non-existent accounts are pre-created and enrolled into the current domain. New accounts without a name provided temporarily display their login name.
- Existing accounts only update explicitly provided profile fields; unprovided fields are retained, and optional fields can be cleared by passing an empty string.
- Passwords, roles, organizations, positions, and permission attributes remain unmodified; individuals outside the roster are untouched. Repeated execution will not duplicate accounts.
- Pre-created accounts have no default password. External authentication continues through existing login channels; when a local password is required, explicitly use the administrator password reset operation.
- A batch request succeeds or fails as a whole. Success returns the user ID corresponding to each login name, whether it was newly created, and whether it newly joined the domain.

For interfaces and examples, see [General User and Credential APIs](api.md#general-user-and-credential-apis). Administrators can still maintain account profiles individually in "Permission Center → Members".

External authentication (LDAP, CAS, OIDC, etc.) and directory synchronization are integrated through JAR identity plugins installed in `backend_data/identity-plugins/<id>/` and registered in `backend_data/identity-plugins.yaml`; auto-provisioning, target domains, domain membership revocation, and global deletion are governed by deployment policy. See [SKILL.md](../SKILL.md) and [Directory Plugin Synchronization](api.md#directory-plugin-synchronization).

## 3. Create Organizations, Add Members, and Assign Positions

Establish the organization tree in "Permission Center → Organizational Structure". One tree is maintained per domain; you can create sub-organizations, rename, or adjust parent organizations, but cannot move an organization under its own subordinate.

Select an organization and add existing personnel of the current domain in "Members". One person can join multiple organizations; memberships have equal status, without distinguishing primary or concurrent roles. Newly added relationships are unlocked by default. To retain this affiliation, click "Lock" on the member row; the UI displays "Locked". To remove it later, click "Unlock" first, then "Remove from this Organization". Locks protect only this specific user-organization relationship, without affecting that individual's transfers in other organizations.

Establish positions in "Permissions and Responsibilities" and manually select assignees. A position can have multiple assignees or remain vacant; assignees must already belong to this organization. Assignments do not change membership affiliations, and position names do not automatically generate permissions. Assignments are retained as long as the user remains a member of that organization; truly leaving the organization automatically revokes all assignments in that organization.

The Agent maintains members using the same set of general interfaces; adjusting all affiliations for an individual at once uses [Complete Organization Membership Replacement](api.md#complete-organization-membership-replacement). For example, if an employee belongs to North Region per roster, is manually added to the Sales Department and locked, with positions manually assigned in both: transferring away from North Region revokes the North position, while the locked Sales Department relationship and position are preserved. Company synchronization does not automatically lock relationships or assign positions.

Before enabling directory plugin synchronization, explicitly lock extra affiliations that need long-term retention, without using source tags or secondary rosters.

## 4. Configure Grants Within the Same Organization

The "Permissions" tab of the selected organization is divided into two sections:

- **Organization Public Permissions**: Fixed two rows: "Direct members only" and "Organization and sub-organization members". Grants inherited from parent organizations are displayed read-only below.
- **Positions**: One row per position, showing assignees, roles, and "Can view whose data", configured on the position row.

Each row has two independent entry points:

| Entry Point | Configured Content |
| --- | --- |
| Set Roles | Existing roles. Permission definitions are still maintained in "Roles" and "Permission Policies". |
| Set Data Scopes | Based on organization (Sub-organizations / Current & sub-organizations / Current level only), Designated organizations (including sub-organizations), Designated organizations (current level only), Assignees of designated positions, Designated members. Combinations are supported. |

**Roles** provide functional, field, and base row permissions that these individuals can personally use. **Data Scopes** only add data rows obtained by individuals within the selected scope via organization grants, without bringing in their personal special approvals, other organization sources, or functional/field permissions.

Roles and data scopes for the same object constitute a single grant in the system; clearing both is equivalent to deleting that grant. When a position is deleted, its own roles and data scopes are deleted together; a position cannot be deleted if assignees remain or if it is referenced by data scopes of other grants.

**Based on organization** uses each person's own organization as a baseline: when granted by members, it is each member's organization; when granted by position, it is the position's organization. When one person belongs to multiple organizations, they are expanded separately and unioned.

**Designated organizations, positions, or members** can span organizations across the current domain; for example, a Sales VP can be granted data of an R&D team without joining R&D. When designating positions or members, only organization grants obtained by them in that organization are calculated.

### Default: Higher-Level Organization Members Can View Lower-Level Organization Data

When creating a root organization, the system automatically adds a "Sub-organizations of the current organization" data scope to the "Organization and sub-organization members" row of that root organization; this is also added during upgrades from 4.0.x. Effects:

- Direct members of the Sales Department (General Manager, Vice General Manager) automatically view data rows obtained by East China and North China members via organization grants;
- East China members can view East China's sub-organizations;
- Members of bottom-level organizations have no subordinates and view no additional data;
- Colleagues within the same organization cannot view each other's data.

This is a regular grant that can be modified or removed. When colleagues within a department need to view each other's data, select "Current & sub-organizations" for that department.

### Specific Individuals Viewing Only Partial Subordinates

All grants take the union; narrow scopes will not narrow broad scopes. For instance, if a VP should only manage East China but resides in Sales, they will be covered by the root organization's default grant. To implement this division of duties:

1. Remove "Sub-organizations of the current organization" from the root organization;
2. Reconfigure by position or department where needed. For example:

| Location | Data Scope |
| --- | --- |
| General Manager Position | Sub-organizations of the current organization (or "Designated organization (including sub-organizations): Sales") |
| Vice General Manager Position | Designated organization (including sub-organizations): East China |

Position personnel turnover only requires updating assignees.

## 5. Enable Row Conditions to Dynamically Adapt to Personnel

Row conditions of base roles can reference account fields or user permission attributes, such as an order's `owner_id` corresponding to a user's business identifier:

```json
{"field":"owner_id","operator":"in","value":"{{principal.业务标识}}"}
```

Configure shared roles once without duplicating rules per person. Organization sharing computes complete conditions per covered member and unions them. For specific operations, types, and missing value behavior, see [User Attribute Row Permission Operations Manual](user-attribute-row-permissions.md).

Check column permissions and other roles simultaneously: when a resource already has an all-row grant, adding a narrow row condition cannot shrink it; a policy configured only with column permissions and no row rules for that resource may also contribute all rows.

## 6. Changes and Revocations

| Operation | Result |
| --- | --- |
| Remove from organization | Locked relationships must be unlocked first; removal atomically revokes all position assignments in that organization; other organizations are unaffected |
| Revoke position assignment | Revokes assignment to that position; membership is retained; does not restore any default broad grants |
| Designated member leaves source organization | Designated scope for that member becomes temporarily inactive, original reference retained; restores upon rejoining. To permanently cancel sharing, delete the scope |
| Disable account | Identity admission halts, and the account no longer contributes to organization sharing; organization and assignment records are retained |
| Re-enable account | Restores according to current relationships; unexpired and unrevoked original tokens/Keys can also be used again |
| Delete organization | Clean up sub-organizations, positions, and grant references first; deletion cleans up all membership relationships in this organization, including locked relationships |
| Delete position | Clean up assignees and grant references first; membership affiliations remain unchanged |
| Remove from domain | Revokes current domain admission as well as intra-domain organizations, assignments, attributes, and direct grants, unblocked by member locks; other domains unaffected |

Global activation/deactivation and global account deletion are executed by domain-free `superAdmin`; global deletion cleans up relationships across domains for that account, unblocked by member locks. Removal by ordinary domain administrators affects only the current domain. When position transfers, departures, or deactivations occur is determined by the business integrating party.

## 7. Batch Acquire API Keys

Each member creates and deletes their own Keys from "API Key" in the bottom-left avatar menu and can hold several per domain; administrators act only to issue Keys for members or to cut off access.

If the deployment provides "Batch Generate and Export Keys" under "Permission Center → Members", use that entry point, selecting checked members or all members in the current domain. Selection can accumulate across pages, and re-searching clears selection; all members in the domain is unaffected by search or pagination. Batch scope excludes built-in domain administrators and disabled accounts; administrators manage their own Keys from the avatar menu too.

By default, members who already have a Key are skipped; revoking existing Keys and re-issuing can be selected explicitly, displaying affected member counts and reconfirming before it runs. Successful execution automatically downloads a CSV listing domain, login account, name, processing result, and new Key; skipped entries have an empty Key. After closing the result modal, you can still click "Download Current Results"; plaintext is cleared upon refreshing, switching away from the Members tab, or navigating away from the page, preventing re-download. If download fails, you can retry downloading current results without re-issuing. If that page entry point is absent, use only the APIs below that the current deployment supports. A missing endpoint or a different response contract is a version mismatch; this document does not establish deployment state.

When specifying the current domain and member roster to the Agent:

- Keys are issued only to members without Keys by default; members with existing Keys are skipped without affecting active credentials.
- Explicitly request re-issuance when key replacement is needed; all of the member's existing Keys become invalid immediately and one new Key is issued.
- When a member's Key leaks, use "Revoke all API keys" on the member row or detail page; all of the member's Keys in this domain stop working immediately. Revoking Keys is not enough when a member leaves (they can still sign in and create new Keys): remove them from the domain or disable the account.
- Plaintext is returned only once in the issuance response and saved by the Agent to the specified delivery file. The server stores hashes and cannot export original Keys again.
- When validation fails for the entire batch, nothing is written; when responses are lost, verify issuance status first—individuals needing plaintext recovery can only be explicitly re-issued.

File delivery and sending credentials to others are distinct actions. Product APIs only provide issuance results, without automatic emails or distribution.

## 8. Verify Results

Open "Effective Permissions" on the member or organization page to view personal data permissions, shared organization data rows, and final results separately, verifying specific sources.

Select at least one ordinary member and one management position to verify: members obtain only their own grants; management positions obtain explicit scopes; personal special approvals do not enter organization sharing; after transfers, removals, or revocations, only still-valid sources are retained.

When valid credentials of target members are available, verify data via actual query entry points. Administrator query success cannot substitute for ordinary member acceptance.
