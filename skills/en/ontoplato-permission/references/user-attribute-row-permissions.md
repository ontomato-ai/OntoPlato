# User Attribute Row Permission Operations Manual

For administrators to configure "everyone views data relevant to themselves". The same rule can be shared by multiple individuals without duplicating policies per person.

**For routine usage, select existing account fields first and configure rules for organization sharing; configuring per person is generally unnecessary.** For business values not present in account profiles, have the Agent batch-save attribute arrays via dedicated endpoints; when the mapping already lives in an ontology class (for example, an employee class holding employee numbers and enterprise WeChat accounts), define a derived attribute that reads it directly instead of storing a copy; manual editing in the UI is used for minor additions and corrections. No external sources, field mappings, or synchronization tasks need to be configured.

This manual describes the following implementation: row-level conditions are unified into a single DSL editor, with user parameters written directly inside condition values. A deployment without this capability cannot use these requests; check the packaged compatibility declaration and target APIs first.

## 1. Determine What to Match

Inspect values actually stored in business data before deciding which user parameter to reference.

| Value Stored in Data | What to Reference | Extra Attribute Required? |
| --- | --- | --- |
| System user ID | `{{account.id}}` | No |
| Account user name | `{{account.userName}}` | No; duplicate names cannot distinguish two individuals |
| Login name | `{{account.loginCode}}` | No |
| Mobile number, email, IMS address, notes | `{{account.mobileNumber}}`, `{{account.email}}`, `{{account.imsAdress}}`, `{{account.notes}}` | No |
| Employee ID, responsible region, or project code not in account profile | `{{principal.attribute_name}}`, e.g., `{{principal.负责区域}}` | Fill in or supply value array in this user's information |
| A value already mapped in an ontology class, such as the employee number by enterprise WeChat account in an employee class | `{{principal.attribute_name}}`, e.g., `{{principal.工号}}` | No per-person values; define a derived attribute once (see the end of Section 2) |

For example, if an order's "owner" stores the login name `zhangsan`, reference the login name rather than replacing it with the system user ID; if the employee ID is already the login name, there is no need to record a duplicate employee ID. Existing account profile fields are all directly provided; credentials like passwords and tokens are not optional business profiles.

Business field and user attribute names can differ, but values must correspond. For instance, if business data stores the region code `east`, the user attribute must also be filled with `east`, rather than the display name "East China".

## 2. Extra Attributes Can Be Batch Imported or Manually Modified

Existing account fields can skip this step.

**Batch Configuration**: Provide personnel and attribute values to the Agent—for example, "Zhang San is in charge of East China and South China; Li Si is in charge of North China"—along with user IDs or login names that clearly identify accounts. The Agent identifies target accounts based on current domain members and invokes the attribute import endpoint, saving and applying changes directly in a single request without a subsequent commit step.

Imports only update attributes provided this time, retaining other attributes; passing an empty array clears the corresponding attribute. Imports do not modify account profiles, roles, or organizations. A single request succeeds or fails as a whole; upon error, the entire batch leaves no partial modifications.

**Manual Addition or Modification**: Navigate to **Permission Center → Members → Select User → Edit → User Attributes → Add Attribute**.

Taking Zhang San being in charge of East China and South China as an example:

- Enter "负责区域" as the attribute name.
- Enter "华东" (East China) and press Enter, then enter "华南" (South China) and press Enter.
- Save user information.

This yields `负责区域 = ["华东", "华南"]`. A single employee ID is saved in the same manner: `工号 = ["E001"]`. The Agent's batch import and UI page editing operate on the same set of attributes; the later save takes effect. For Agent usage, see [Skill](../SKILL.md).

These values are saved in that user's intra-domain information and read directly during subsequent queries without needing to be passed with every query. To change scopes, modify this set of values without altering rules or configuring import/synchronization workflows. Modifying existing profile data such as account name or mobile number is still handled in the original account profile without creating duplicates.

Attribute names only appear in the parameter catalog after at least one member saves a non-empty value. If the rule modal is already open, close and reopen it to re-read. Different members share the same attribute name (e.g., all using "负责区域").

**Values already in an ontology class: derived attributes.** For example, members sign in with enterprise WeChat (the login name is the WeChat account) while business data is authorized by employee number, and the mapping between the two exists only in the employee class. Define `工号` as a derived attribute: tell the Agent the attribute name `工号`, the source class `员工`, that `企业微信账号` is matched against the member's login name, that `工号` is the value, and whether case is ignored. Administrators can create, edit and delete definitions on the **User attributes** page of permission management, or have the Agent save one through the derived-attribute API; both go through the same checks, see the [API Reference](api.md). An attribute name cannot be renamed after creation; delete it and create it again. After a deletion, conditions referencing it get no value and can only let members see fewer rows. Only a domain administrator or a member with full data access can define or delete a derived attribute, and the account side matches by login name or account ID only.

- When permissions are checked, each person's employee numbers are read from the employee class by login name; when one account matches several employee records, all numbers count. A changed employee record applies on the next query without import or synchronization.
- Rules reference it like any user attribute, `{{principal.工号}}`. In the parameter list, derived attributes form their own group naming the class field they come from.
- The member page's **Roles and Organization** tab shows the derived attribute's source read-only, and each person's values only if you have column permission on the employee class's `工号` field. Change the employee records to change the values; neither the page nor imports can.
- An attribute name cannot be both derived and stored: clear members' stored `工号` before defining it, and after that it can no longer be imported or typed in.
- The match mode is part of the definition: case-sensitive by default, or case-insensitive. The enterprise WeChat plugin lowercases login names by default while the employee class usually keeps the original spelling, so choose case-insensitive then; the member page's source note shows the chosen mode.
- If the employee class cannot be read (data source failure, deleted class or field), queries using `工号` fail with an error rather than silently showing no data.

## 3. Configure a Rule

Navigate to **Permission Center → Permission Policies**, create a policy of data permission type and save it, then click **Data Permissions** on that policy, select the data resource, and switch to "Row-Level Filtering".

Row-level filtering features a single JSON condition editor where fixed values and user parameters are written together. **User Parameters** below the editor can be expanded, grouped into account fields, custom attributes, derived attributes (when the domain defines any), and organization fields, listing names, single-value or array indicators, and reference syntax; place the cursor inside the quotes of a condition value, then click a parameter to insert it at the cursor position.

Taking sales opportunities as an example: "owner" stores real name, while "supporters" stores multiple names separated by pause marks with no spaces, such as `张三、李四`. Zhang San can view all opportunities owned by himself, plus opportunities within his responsible region where he is listed in supporters:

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

The four branches of the roster correspond to "sole person, listed first, listed in the middle, listed last", thus matching the exact full name only; `张三` matches only the full "张三" and will not match `张三丰、李四`. Do not write `"%{{account.userName}}%"`: that represents substring matching, which would allow Zhang San to view opportunities listing only Zhang Sanfeng. If delimiters or spaces differ, replace the pause mark according to actual data.

Key writing principles:

- **Single Values and Arrays.** Account profiles are single values, usable for `=`, `!=`, `like`, etc., and can be concatenated into `like` text such as `"{{account.userName}}、%"`; they can also be combined with fixed values in the same list, such as `"in"` paired with `["East China","{{account.notes}}"]`. Custom attributes are arrays and can only serve individually as the entire value of an `in` condition, such as `"value":"{{principal.负责区域}}"`. Concatenating an array into `like` text, using it for `=`, or placing it in a list will report an error on save indicating which condition, which parameter, and what type is incorrect, without automatically converting to another operation.
- **Compare String Fields Only.** For conditions referencing parameters, the field must be varchar/text.
- **Combinations.** Multiple parameters and fixed conditions can be combined using `and`, `or`, and `not`; `not` can wrap only a single condition, so multiple conditions must first be combined with `and`/`or`.
- **Literal `{{`.** Unescaped `{{` must be a valid reference; errors such as `{{acount.userName}}` will cause save failures. To match literal `{{`, write `\{{` (represented as `"\\{{"` in JSON editor text). The parameter catalog provides ready-to-use syntax, with `{`, `}`, and `\` already escaped when present in attribute names.
- **User Values as Data Only.** Values are substituted verbatim without being parsed as conditions or references. In `like` text, `%`, `_`, and `\` within values match only the literal characters themselves; for example, a person whose name is `%` will not match all rosters, and `a_b` will not match `acb`; only `%` and `_` written into the template act as wildcards. In `like` text with parameters, `\` escapes the next character (literal `%` is written `\%`, which is `"\\%"` in JSON); orphan `\` characters before parameters or at the end will fail on save. You can also specify `"escape":"!"` on conditions to use another escape character, as in standard DSL.

**Unfilled Parameters.** When an individual's parameter is empty or cleared, comparison results using it evaluate to "unknown": considered neither true nor false, identical to NULL comparisons in databases.
- In an `or`, any other satisfied branch still yields rows. In the example above, if Zhang San has no responsible region filled, he can still view all opportunities he owns; the supporters portion, requiring region simultaneously, yields no rows.
- `and` does not evaluate to true due to unknown.
- Wrapping unknown with `not` remains unknown, and therefore does not release all data due to missing values.
- For list `"in"` paired with `["East China","{{account.notes}}"]` when notes is empty, rows with region East China remain true, while other rows are unknown. Wrapping with `not` yields no rows, which is not equivalent to deleting the empty value and writing `not in ["East China"]`.
- Empty values do not turn into full-match patterns like `like "%%"`.

**Supervisor Aggregation.** When a supervisor aggregates subordinates' data, the system applies the entire condition per member using that member's own values, then merges results. When person A manages East China and person B manages North China, the supervisor views data for "East China + A" and "North China + B", never a mismatch like "East China + B".

Select allowed fields in "Column-Level Permissions", then click "Save All Configurations". Row conditions determine which records are accessible, while column permissions determine which fields can be viewed; both must be verified.

## 4. Grant Rules to Personnel

In **Permission Center → Roles**, add this policy to a role, then choose the appropriate authorization method:

- To designated personnel: Grant the role in member editing.
- For organization members to share: Configure the shared role in **Organizational Structure → Select Organization → Permissions and Responsibilities**.
- Tied to position assignments: Grant the role to position assignees in the Organization Grants list, then assign members belonging to this organization.

The role must also have menu and API permissions required to use corresponding functions. Service upgrades automatically refresh the API catalog; the domain administrator role includes enabled new interfaces, while other administrative roles responsible for imports or organization maintenance must be explicitly granted corresponding interfaces. Saving a policy without granting the role does not confer permissions to personnel.

When organization data rollup is needed, select recipients and shared scopes in the Organization Grants list. Recipients can be organization members or position assignees; scopes can combine organizations, positions, and designated organization members. The system applies conditions per valid covered member and merges them, without bringing in personal special approvals or out-of-scope sources; fields remain determined by the visitor's own role.

## 5. Verify Actual Enforcement

Using the example in Section 3, verify with two ordinary members first—for example, Zhang San in charge of East China and South China, Li Si in charge of North China—and prepare an opportunity where supporters is `张三丰、李四`.

1. In **Members → Permissions**, check role sources and "Final Effective Data Permissions", confirming values have been substituted into conditions; unfilled parameters do not appear in row-granting conditions.
2. Query the same dataset using each identity. Zhang San should view: all opportunities he owns, including those outside East China and South China; plus opportunities in East China and South China where supporters includes "张三". He cannot view opportunities listing only Zhang Sanfeng. Li Si follows the same logic, restricted to North China. Viewing self-owned opportunities outside the region is the intended behavior of this rule, not a data leak.
3. Clear Zhang San's responsible region, re-inspect and query: only self-owned opportunities remain. Then change the region to `["North China"]`: results update accordingly without modifying the policy.
4. If using shared organization data, verify scopes again after adding/removing members, changing attributes, or switching position assignees.

If both individuals view all data, check whether `All Data Permissions` or other all-row grants exist. Permissions merge multiple sources; adding a narrow rule will not shrink all-row grants from other sources; configuring only column permissions without row rules for a resource may also contribute all rows.

| Symptom | How to Troubleshoot |
| --- | --- |
| Parameter catalog lacks custom attributes | Check whether non-empty values are saved in the current domain, and whether the rule modal was closed and reopened |
| A derived attribute has no value | Check the derived values on the member page's "Roles and Organization" tab (column permission on the source field required); the source class's match field must equal the member's account field (including case when the match mode is case-sensitive) |
| Queries fail with "Derived user attribute … could not be read" | The source class's data source failed, or the class or field was deleted; fix the source or change or delete the definition |
| Editor still shows "User attribute parameter rules / Fixed DSL conditions" toggle | The deployment lacks the current parameter contract; check the packaged compatibility declaration and target APIs first |
| Type error reported on save | Adjust per hinted condition location: arrays can only serve as the sole value of an `in`; single values used in `in` must be written as a list |
| Rule saved but no data visible | Verify data values, user attribute values, role grants, and column permissions |
| Data still visible after clearing array | Cleared parameter causes comparisons using it to evaluate as unknown; other satisfied branches in an `or` (such as self-owned) still yield rows; check other valid grants |
| Roster listing only "Zhang Sanfeng" is visible to Zhang San | Condition written as substring match `"%{{account.userName}}%"`; change to four-branch exact match per Section 3 |
| Field deleted or rule invalid | Should explicitly report an error, not fall back to an unconditional query |
| M3 data source query errors "cannot match a literal %, _ or \" | User parameter value contains `%`, `_`, or `\`; M3 cannot verify literal matching, so it refuses the query rather than broadening scopes; verify attribute values first; when values are correct, do not modify real data to bypass restrictions—choose supported conditions preserving permission semantics or complete the adapter |

Account profiles are globally shared, while custom permission attributes and derived attribute definitions are saved per domain. Modifying account profiles may affect rules referencing the same field in other domains; maintaining custom attributes in different domains takes effect independently.

This manual requires readable user parameters and organization grant lists and cannot mix request formats with earlier versions. For account, organization, position, and batch credential operations, see [Permission Architecture Configuration Guide](permission-guide.md); for Agent request examples, see [API Reference](api.md).
