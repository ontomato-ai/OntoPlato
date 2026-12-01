# Identity and access

Read this page to determine which domain an Agent works in and whose identity it uses, what grant an operation requires, or why two accounts see different data.

## Confirm the account and current domain

In OntoPlato, one account can join multiple domains, but membership, role assignments, application entries, and row/column data permissions all apply separately to the **current domain** and do not carry across domains.

- **Check a member's effective permissions**: ask the domain administrator to open **Permissions → Members**, open the member details, and review the member's roles and effective permissions.
- **External Agent access**: when calling Ontology Query or another external entry point, obtain an API key or sign-in token for the target domain as described in the [Quickstart](../quickstart.md#before-you-start).
- **In-platform runs**: agent tasks started by a user or triggered by the platform use the execution identity that the host prepared for that run.

<a name="identify-the-required-grant"></a>

## Identify the required grant

When access is denied or a field is missing, ask the domain administrator to check the matching grant for the operation type:

| Operation | Ask the domain administrator to check |
| --- | --- |
| Open an application or call an interface | Membership in the target domain, and the operation grant for the corresponding application entry or interface |
| Read business objects or metrics | Access permission for the corresponding object type, plus the required row and field (column) permissions |
| Run a business action | Action execution grant on the target object and its scope |
| Change members, roles, or permission configuration | The grant for the corresponding administrative operation |

If two accounts get different results for the same business data, compare their effective permissions under **Permissions → Members**, then trace the specific rules through **Roles** and **Permission policies**. After changing permissions, run the [Quickstart](../quickstart.md) with the account the business will actually use to confirm the effect.

## Diagnose or configure domain permissions with an Agent

To troubleshoot a permission error, or to have an Agent manage members, organizations, roles, permission policies, and API keys in bulk as required, read this repository's [permission configuration skill](../../../platform/agent-skills/en/ontomato-permission-config/SKILL.md#preparation-and-identity).

Follow three ground rules:

1. Prepare administrative credentials for the target domain in advance, and always identify accounts by login name (`loginCode`) or stable `userId`, never by guessing from display names. The read/write interface contract is defined by the API reference shipped with the skill.
2. To control which rows are visible by user attribute, read the [user-attribute row permissions reference](../../../platform/agent-skills/en/ontomato-permission-config/references/user-attribute-row-permissions.md) first.
3. After changing permissions, do not stop at a successful write response. Read back the final effective grants and verify them as described in [Verification and delivery](../../../platform/agent-skills/en/ontomato-permission-config/SKILL.md#verification-and-delivery).

If the work involves process role configuration in a workflow, see this repository's [Process Admin skill](../../../platform/agent-skills/zh/ontomato-process-admin/SKILL.md).
