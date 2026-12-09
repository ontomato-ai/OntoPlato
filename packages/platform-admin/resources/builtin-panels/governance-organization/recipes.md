# 组织架构（governance-organization）

本页管理本域的组织树、各组织的直属成员、组织岗位及其角色与共享数据范围，以及合并展示本组织规则与上级继承规则的组织公共权限。

## 页面状态（`manifest.state`）

- `selectedOrg`（`platform:OrgUnit`，`deepLink: true`）：当前选中的组织单元。
- `tab`（`"members" | "positions" | "orgPermissions"`，`deepLink: true`）：右侧工作区页签——`members`（本组织成员）、`positions`（岗位）或 `orgPermissions`（组织权限）。
- `treeSearch`（`deepLink: true`）：组织树搜索词；节点展开状态留在组件内部，不进地址。
- 弹窗与编辑态（均为公开状态，不写入地址）：
  - `unitDialog`（`"" | "create" | "edit"`）：新建或编辑组织单元弹窗。
  - `createParentId`（`string`）：打开新建弹窗时按当前选中组织捕获的上级组织 ID；空字符串表示让属主按当前树决定默认值（空域为根组织）。
  - `addMemberDialog`（`boolean`）与 `addingMember` / `addingMemberUserId`：向当前组织添加直属成员弹窗及已选候选人。
  - `positionDialog`（`"" | "create" | "edit"`）与 `editingPosition`（`platform:OrgPosition`）：新建或编辑组织岗位弹窗。
  - `grantDialog`（`"" | "roles" | "scopes"`）与 `editingGrant`（`platform:OrgGrant`）：设置角色或设置共享数据范围弹窗（主键形如 `organization:<orgId>`、`subtree:<orgId>` 或 `position:<positionId>`）。
  - `permissionUser`（`platform:User`）：非空时打开该成员的有效权限只读视图弹窗；配合 `permissionTab`（`"overview" | "orgShares" | "api" | "data"`）与 `permissionDataScope`（`"effective" | "subject" | "managed"`）切换概览与菜单、组织共享、接口权限和数据权限（最终生效/主体授权/所管组织）。

## 常见操作指引

1. **查看某个组织的成员、岗位或组织权限**：用 `present` 设置 `selectedOrg` 和 `tab`（`"members"`、`"positions"` 或 `"orgPermissions"`），再用 `observe_display` 读取 `orgHeader`、`membersList`、`positionsList` 或 `commonGrantsList`。
2. **新建或编辑组织单元**：用 `present` 设置 `unitDialog: "create"`（默认上级为 `selectedOrg`，域内无组织时建根组织）或 `unitDialog: "edit"`，用 `fill_form` 填写 `createUnitForm` 或 `editUnitForm`，用户确认后通过 `page_action` 提交保存。
3. **删除组织单元**：通过 `orgHeader` 的 `delete`（`orgUnits.delete`）发起；删除将在单事务内自底向上级联清理该组织及其下全部子组织、成员归属（含已锁定）、岗位与任职、组织授权以及指向它们的共享数据范围引用，确认弹窗会提前列出受影响数量。
4. **管理本组织直属成员**：
   - 添加成员：用 `present` 打开 `addMemberDialog: true` 并选择 `memberCandidatePicker`（或直接填写 `addingMember`），确认后执行 `addMemberSubmit`（`orgUnits.addMember`）。
   - 锁定 / 解锁 / 移出：直接对 `membersList` 行执行 `lockMember`、`unlockMember` 或 `removeMember`（已锁定成员须先解锁才能移出）。
   - 查看有效权限：设置 `permissionUser` 为目标成员的 `platform:User` 引用即可打开只读有效权限视图，并用 `permissionTab`（`overview` / `orgShares` / `api` / `data`）和 `permissionDataScope`（`effective` / `subject` / `managed`）分别观察 `userEffectivePermissions`、`userEffectiveOrgShares`、`userEffectiveManagementOperations`、`userEffectiveDataPermissions`、`userEffectiveSubjectDataPermissions`、`userEffectiveManagedDataPermissions`。
5. **新建或编辑组织岗位**：用 `present` 设置 `positionDialog: "create"` 或 `{ positionDialog: "edit", editingPosition }`，用 `fill_form` 填写 `createPositionForm` / `editPositionForm`（任职人员仅限本组织直属成员），确认后通过 `page_action` 保存；删除岗位使用 `positionsList` 行的 `deletePosition`（`orgPositions.delete`）。
6. **设置角色与共享数据范围**：
   - 将 `editingGrant` 设为 `organization:<orgId>`、`subtree:<orgId>` 或 `position:<positionId>`，并将 `grantDialog` 设为 `"roles"`（`grantRolesForm`）或 `"scopes"`（`grantScopesForm`），用 `fill_form` 修改后通过 `page_action` 提交 `platform:OrgGrant.save`（组织授权与数据范围规则见 `ontoplato-permission`）。

## 组织权限表

`commonGrantsList`（`grants` 读法）展示本组织可编辑规则与上级继承规则（`fields.inherited`、`fields.sourceUnit`）；继承行无行操作。
