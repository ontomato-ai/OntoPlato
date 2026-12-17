# 管理本体建模范围

对项目级「本体建模范围」做定向增删改查：范围决定哪些数据源/表/字段参与本体建模。范围**变更**本身仍用 `revision` 乐观锁；而后续一切来源可归因写入（字段映射、身份规则、关系连接、知识采纳）由平台按**当前**范围逐条校验来源引用，不需要调用方携带 `scope_hash`（传了也不阻断）。适合「排除这张日志表 / 把某个字段纳入建模 / 查看当前范围冲突」类请求。

工作流（写操作必须先预览后应用）：
1. `op=read`：读当前范围（`revision`、`scope_hash`、逐条 include/exclude 状态、`conflicts`、`suppressed_mappings`、`stale_rules`）。后续写操作所需的 `expected_revision` 从这里取。
2. `op=preview`：传 `expected_revision` + `changes`，拿到 `impact_hash` 与影响摘要（新增/仍存/已解除的依赖冲突）。**不落库**。
3. `op=apply`：传 `expected_revision` + `impact_hash` + 与 preview 完全一致的 `changes`，落库并 `revision+1`。

这是原子业务 Tool，不是流程执行器；依据读取、建模决策和多步计划由 Harness Agent 用 DeepAgents 原生工作区/shell 能力完成。

## 范围变更（changes）

每项 `{target_type, datasource_id, direct_state, table_name?, table_schema_id?, field_name?, field_key?, reason?}`：
- `target_type`：datasource / table / field（field > table > datasource 继承，下级可覆盖上级）。
- `direct_state`：`include`=参与、`exclude`=排除、`inherit`=清除本级直接规则回退继承。
- `reason` 只用于留痕，可不填。
- table/field 需能唯一定位（`table_schema_id` 或 `table_name`；field 另需 `field_key` 或 `field_name`），拿不准时先用 `op=read` 查 `items` 里的 `resource_key`/`table_name`/`field_name`。

## 冲突处置

- `op=resolve_conflicts`：处理「已排除来源仍被映射/规则引用」的冲突。`action=keep_as_include_exception`（把来源改为参与例外）、`suppress_mapping`（软停用冲突映射）、`reactivate_mapping`（恢复被软停用的映射），配合 `mapping_ids` + `reason`。
- `op=resolve_stale`：处理因数据源结构变化而失效的历史范围规则。`action=delete`（删除）或 `rebind`（重新绑定到同层级 `target`，需 preview 的 `impact_hash`）。

## 行范围（`op=apply_row_scope`）

「范围」包含两层：**结构范围**（哪些数据源/表/字段参与建模，用 `changes`）与**行范围**（表里哪些行算数，用本 op）。
典型场景：源里已有软删除行（`deleted=1` / `is_deleted=1` / `deleted_at IS NOT NULL` / `status='DELETED'`），
这些行会污染身份唯一性校验与字段画像，并随数据同步被发布出去。

- 一次改一个数据源（MVP 行范围是数据源级）：`datasource_id` + `row_scope`。
- 条件列必须是该数据源真实物理列（先用 `fetch_schemas` 确认）；`is_deleted` 这类列即使在建模时被当"技术字段忽略为属性"，**仍可作为过滤列**。
- 语义是**排除**：命中条件的行被排除。`match_mode=any`（默认，任一命中即排除）/ `all`（全部命中才排除）。
- **先 dry_run 再落库**：`dry_run=true` + `table_name` 返回 `before/after/excluded` 行数（文件型精确；在线关系型不执行全表 COUNT）。
- 落库返回 `revision`（仅 hash 实际变化时 +1）、`scope_hash`、`invalidations`（本体完成度/映射 IR/发布校验需重跑）、
  `reminders`（**已发布到目标端的数据不会自动收敛，需重新同步**）。
- 清除行范围：`row_scope: null` 或 `enabled:false` 或空 `exclusions`。
- 行范围与结构范围共用 `revision`/`scope_hash`：`op=read` 返回 `row_scopes` 与 `revision`；行范围变化同样会让下游校验失效。

## 输出

`success` + `data`；read 返回范围清单与冲突摘要，preview 返回 `impact_hash` + `conflict_summary` + `new/existing/resolved` 依赖分组，apply/resolve 返回最新 `revision`/`scope_hash` 与刷新事件。范围变更会使本体完成度校验、映射 IR 校验、发布校验失效（`invalidations`），改完需重新走对应校验。

有新增活动引用时，应用会暂停让用户选择；取消或先改绑返回 not_applied，不得汇报已排除。历史待办不触发此确认。
