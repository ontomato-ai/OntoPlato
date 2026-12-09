# 组织架构（governance-organization）

本页管理本域的组织树和各组织的结构（直属成员、岗位与任职），以及每个组织给出去的授权：给本组织及下级全体成员、给本组织直属成员、给本组织每个岗位的角色和共享数据范围，并列出上级组织继承下来的授权。某个成员的有效权限在成员详情页查看。

## 页面状态（`manifest.state`）

- `selectedOrg`（`platform:OrgUnit`，`deepLink: true`）：当前选中的组织单元。
- `tab`（`"members" | "positions" | "grants"`，`deepLink: true`）：右侧工作区页签——`members`（成员）、`positions`（岗位）或 `grants`（授权）。
- `treeSearch`（`deepLink: true`）：组织树搜索词；节点展开状态留在组件内部，不进地址。
- 弹窗与编辑态（均为公开状态，不写入地址）：
  - `unitDialog`（`"" | "create" | "edit"`）：新建或编辑组织单元弹窗。
  - `createParentId`（`string`）：打开新建弹窗时按当前选中组织捕获的上级组织 ID；空字符串表示让属主按当前树决定默认值（空域为根组织）。
  - `addMemberDialog`（`boolean`）与 `addingMember` / `addingMemberUserId`：向当前组织添加直属成员弹窗及已选候选人。
  - `positionDialog`（`"" | "create" | "edit"`）与 `editingPosition`（`platform:OrgPosition`）：新建或编辑组织岗位弹窗。
  - `editingGrant`（`platform:OrgGrant`）：非空时打开授权弹窗，在一个表单里改这条授权的角色和共享数据范围（主键形如 `subtree:<orgId>`、`organization:<orgId>` 或 `position:<positionId>`）。
- `memberDetailPath`（外部输入）：成员详情页地址，成员行「查看权限」带 `selected` 与 `tab: "roles"` 跳过去。

## 常见操作指引

1. **查看某个组织的成员、岗位或授权**：用 `present` 设置 `selectedOrg` 和 `tab`（`"members"`、`"positions"` 或 `"grants"`），再用 `observe_display` 读取 `orgHeader`、`membersList`、`positionsList` 或 `grantsList`。
2. **新建或编辑组织单元**：用 `present` 设置 `unitDialog: "create"`（默认上级为 `selectedOrg`，域内无组织时建根组织）或 `unitDialog: "edit"`，用 `fill_form` 填写 `createUnitForm` 或 `editUnitForm`，用户确认后通过 `page_action` 提交保存。
3. **删除组织单元**：通过 `orgHeader` 的 `delete`（`orgUnits.delete`）发起；删除将在单事务内自底向上级联清理该组织及其下全部子组织、成员归属（含已锁定）、岗位与任职、组织授权以及指向它们的共享数据范围引用，确认弹窗会提前列出受影响数量。
4. **管理本组织直属成员**：
   - 添加成员：用 `present` 打开 `addMemberDialog: true` 并选择 `memberCandidatePicker`（或直接填写 `addingMember`），确认后执行 `addMemberSubmit`（`orgUnits.addMember`）。
   - 锁定 / 解锁 / 移出：直接对 `membersList` 行执行 `lockMember`、`unlockMember` 或 `removeMember`（已锁定成员须先解锁才能移出）。
   - 查看有效权限：成员行的「查看权限」跳到成员详情页的「角色与组织」页签，那里列出这个人每项角色和共享数据来自哪条授权；本页不另显示有效权限。
5. **新建或编辑组织岗位**：用 `present` 设置 `positionDialog: "create"` 或 `{ positionDialog: "edit", editingPosition }`，用 `fill_form` 填写 `createPositionForm` / `editPositionForm`（只管名称、描述和任职人员，任职人员仅限本组织直属成员），确认后通过 `page_action` 保存；删除岗位使用 `positionsList` 行的 `deletePosition`（`orgPositions.delete`）。岗位的角色和数据范围走下一条的授权表单。
6. **设置授权（角色与共享数据范围）**：将 `editingGrant` 设为 `subtree:<orgId>`、`organization:<orgId>` 或 `position:<positionId>`，用 `fill_form` 修改 `grantForm` 后通过 `page_action` 提交 `platform:OrgGrant.save`。表单字段：
   - `/roleIds`：角色。
   - `/relativeScope`：按组织位置的单选，`none`（不额外共享）、`self_organization`、`self_subtree` 或 `self_descendants`；直属成员与岗位的授权以该组织或岗位所在组织为基准，「及下级全体成员」的授权以每个成员自己所在的组织为基准。
   - `/targets`：另外指定的组织、岗位或成员，取值 `subtree:<orgId>`（含下级）、`organization:<orgId>`（仅直属成员）、`position:<positionId>` 或 `member:<orgId>:<userId>`。
   - 改动这两个数据范围字段后，`/targets` 的说明文字给出保存后会多看到哪些人的数据；组织授权与数据范围规则见 `ontoplato-permission`。

## 授权表

`grantsList`（`grants` 读法）依次列出本组织给出去的授权：本组织及下级全体成员、本组织直属成员、本组织每个岗位，再列上级组织继承下来的授权（`fields.inherited`、`fields.sourceUnit`）。`recipientDisplay` 带给谁和现在是哪些人；本组织的行可「编辑」，继承行只能「去来源组织修改」（切到来源组织的授权页签）。
