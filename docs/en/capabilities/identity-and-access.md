# Identity and access

Read this page to determine which domain an Agent works in and whose identity it uses, what grant an operation requires, or why two accounts see different data.

## Confirm the account and current domain

In OntoPlato, account profiles and passwords are platform-wide, and one account can join multiple domains; however, domain membership, organizations and position assignments, role assignments, API keys, application entries, and row/column data permissions all apply separately to the **current domain** and do not carry across domains.

- **Check a member's effective permissions**: a domain administrator can open **Permissions** from the sidebar (or go to **Ontology manager → Governance**, which shares the same set of pages), open **Members**, click into a member's details, and inspect basic info, roles and organizations, and the server-computed **Effective permissions** (including the source of each permission and entry admission checks).
- **Grant by organization and position**: select an organization in **Organization**. The **Members** and **Positions** tabs only hold who belongs to it, which positions it has and who holds them; the **Grants** tab lists in one table every grant the organization gives (to all members of it and its descendants, to its direct members, and to each position) plus the grants inherited from parent organizations. One dialog edits a grant: choose its roles, then whose data its holders can also see. That data can be chosen by organization position (direct members, all members and descendants, or descendant organizations only, which follow organization changes automatically) or by naming organizations, positions or members, and the dialog shows whose data will be added once saved. The **Roles & organization** tab of a member's details lists every grant reaching that member from organizations and positions; click the organization to edit it there.
- **Remove from domain vs. delete global account**: "Remove from domain" revokes only the account's membership and assignments in the current domain without deleting the global account; deleting an account globally requires a super administrator in **Super Admin Console**.
- **API key management**: an API key belongs to one member in the current domain and calls the platform with that member's identity and permissions in the domain (request header `X-API-Key`). Each member creates and deletes their own keys—several if needed—under **API keys** in the account menu at the bottom-left avatar; the plaintext key appears only once, at creation. Keys can be created and deleted only from a signed-in page, not by a request authenticated with an API key. Under **Permissions → Members**, **domain administrators** only see whether a member has a key, **Revoke all API keys**, and batch-issue and export keys (optionally revoking existing keys first); batch issuance, too, accepts only a signed-in session. When a member leaves, remove them from the domain or disable the account—revoking keys alone does not stop them from signing in and creating new ones.
- **External Agent access**: when calling `ontoplato-query` or another external entry point, obtain an API key or sign-in token for the target domain per [Quickstart](../quickstart.md#prepare-the-skill-package-and-access-credentials).
- **In-platform runs**: user-initiated agent tasks on the platform always inherit the signed-in user's permissions; automated/scheduled trigger runs use the configured execution identity.
- **External authentication and directory sync**: the platform natively provides only local accounts; external password authentication, redirect SSO, and directory sync are all integrated through [identity plugins](../identity-plugins/development-and-install.md). External authentication proves only "who the user is"; in-platform permissions remain governed by domain roles and policies.

The standalone Members, Roles, and Permission policies lists share one table workspace: the table area fills the remaining page height even with few records, while rows keep their normal height. Longer results scroll inside the table, keeping column headings and bottom pagination visible. Related tables inside detail pages size to their content.

<a name="identify-the-required-grant"></a>

## Identify the required grant

Permission policies are divided along three clear boundaries: **Management operations** (view and change granted separately), **Entries and objects** (application entries, panels, projections, components, agents, actions, metrics, triggers, etc.), and **Business data** (row conditions and column permissions per ontology class). When access is denied or a field is missing, ask a domain administrator to check the matching grant for the operation type:

| Operation | Ask the domain administrator to check |
| --- | --- |
| Open an application or call an interface | Membership in the target domain, and the matching application entry or object grant in **Entries and objects** policies |
| Read business objects | Access permission for the corresponding object type in **Business data** policies, plus the required row conditions and field (column) permissions |
| Search or run a published metric (MetricView) | `USE` permission on that MetricView (`MetricView/USE`) in **Entries and objects** policies, plus **Business data** row/column permissions on the underlying object types (without `MetricView/USE`, even full access to all source data will not allow searching or executing that metric) |
| Run a business action | Execution grant on the target action and its target objects |
| Modify members, roles, or system configuration | View and change grants for the corresponding operations in **Management operations** policies |

Keep the following authorization evaluation rules in mind when diagnosing data differences:

- **Additive union, no explicit deny**: grants from all of a user's active roles combine as an additive union; adding a narrower rule does not restrict an existing broader grant. Default roles created with a domain (such as the reserved `domain_member` role) and their default grants take effect only at domain creation; once revoked by an administrator, they are not restored on re-login or directory sync.
- **Rows filtered before query, columns masked at the output boundary**: row conditions are combined with query conditions using `AND` before querying the database, so unauthorized rows never enter aggregations; column permissions (**Detail** / **Group only**, where **Group only** allows a field to participate in group-by aggregation) mask unauthorized field values at the response boundary (preserving column names and class definitions), allowing restricted fields to participate in internal calculations without exposing raw values directly.
- **Class visibility depends on column permissions (with extra checks in instance graph)**: in ontology overview and table browsing, a class is visible as long as it has at least one field with **Detail** or **Group only** (can participate in group-by aggregation) permission (or full data access); classes with no usable fields do not appear. Note: the **instance graph** additionally checks class admission, run scope, and aggregation-usable permission on the primary key (either **Detail** or **Group only** permission on the primary key satisfies this), so a class visible in the overview may still be hidden in the instance graph.
- **Organization grants and data-sharing boundaries**: joining an organization does not automatically confer permissions; explicit organization or position grants must be configured. Row scope gained via organization data sharing merges only row conditions and never transfers another user's column permissions or individual special grants. Deleting an organizational unit first shows cascading impact statistics and then cleans up bottom-up within a single transaction upon confirmation.

If two accounts get different results for the same business data, compare their effective permissions under **Permissions → Members** first, then trace the specific rules through **Roles**, **Permission policies**, and **Organizations**. After changing permissions, run [Quickstart](../quickstart.md) with the actual business account to confirm the effect.

## Diagnose or configure domain permissions with an Agent

To troubleshoot a permission error, or to have an Agent manage members, organizations, roles, permission policies, and API keys in bulk, read `skills/en/ontoplato-permission/SKILL.md` in this repository.

Follow three ground rules:

1. Prepare administrative credentials for the target domain in advance, and always identify accounts by login name (`loginCode`) or stable `userId`—never guess from display names. Follow the API reference bundled with the skill for read/write endpoints.
2. When controlling visible row scope by user attribute (`{{account.<field>}}` or domain custom array attribute `{{principal.<attribute>}}`), read the user-attribute row-permission reference bundled with `ontoplato-permission` first; a custom attribute is either stored per member or derived from an ontology class (for example, an employee number read from an employee class by login name), and derived values are read when permissions are checked without import or synchronization; note that if the current user lacks the referenced attribute value, that parameterized rule evaluates to always-false rather than opening full access, while a derived attribute whose source class cannot be read makes the query fail.
3. After changing permissions, do not stop at a successful write response—read back the final effective grants and verify them per the skill's verification and delivery steps.

If the work involves process role configuration in a workflow, see `skills/en/ontoplato-workflow-admin/SKILL.md` in this repository instead.
