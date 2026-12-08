# 执行映射规则样例试跑

对数据库中已持久化的当前规则版本执行样例试跑，并保存与规则版本绑定的验证结果。调用方传入 `sample_rows` 时仅返回预览，不改写已保存的验证结果，也不能用来获得空样本豁免。受控验证记录是审计事实，不修改本体、字段映射或规则内容；用户要求“不修改本体或既有映射”时仍可执行本工具。

这是原子业务 Tool，不是流程执行器；依据读取、规则设计和多步计划由 Harness Agent 使用 DeepAgents 原生工作区/shell 能力完成。

用 `op=dry_run` 运行已保存的规则。用 `op=compare_samples, run_id=...` 对原试跑冻结的代表样例执行当前规则，查看修改前后的值、依据与变化行数。比较只生成预览，当前版本的发布证据仍需独立试跑。

回执中的 `output_entity`、`output_attribute` 是预览目标。每个样例的 `expected_effect` 说明会提供属性值、留空、跳过或失败。`target_instance` 仅在有效映射、身份来源与样本对应且有完整可见身份值时提供候选实例键；其他情况给出原因。试跑不会确认目标实例是否已经存在或已经写入。

## 样例试跑范围

本工具不接受调用方规则正文：

- 省略 `mapping_definition_ids`：对当前本体全部持久化规则执行样例试跑。
- 传非空 `mapping_definition_ids`：只执行指定的稳定映射键；单条也可传 `mapping_definition_id`。日常修改时传本次变更与受影响的规则键。需要全量验收时再省略此参数。选择范围不会复用旧批次的验证结论。

不要把规则数组当作筛选条件。空选择器会被拒绝，找不到的稳定映射键会在 `missing_mapping_definition_ids` 中返回。

每条试跑保存规则版本、运行 ID 及样本统计。单条试跑会在 `sample_review.examples` 返回至多六条代表样例，优先覆盖实际出现的成功、空值、失败和跳过。批量回执用 `sample_results` 返回至多三条异常索引。按 `run_id` 读取映射上下文的试跑结果即可查看当时的成功值和依据。敏感字段受项目策略约束。旧记录只展示当时留存的明细。

## 结果边界

- 要验证某条映射，请从检查结果的 `mapping_definition_id` 或 `mapping_targets` 取稳定映射键，传入 `mapping_definition_ids` 并省略 `sample_rows`。传入的键是字段映射标识，规则版本由平台选择。
- `sample_mode=project_source` 表示由平台取样。`evidence_status=verified` 表示本次所选规则均有已保存且与对应版本匹配的通过证据。逐条核对 `validation_results` 中的 `rule_version_id`、`run_id` 和 `summary.status`。`not_verified` 时检查具体规则的 `issues` 和 `sample_unavailable_issues`。
- `sample_mode=caller_preview` / `evidence_status=preview_only` 表示手工样本预览。`evidence_status=persistence_failed` 时查看已提交段的 `validation_results`，并将其余部分视为未完成。
- 试跑更新的是当前规则的观察记录。工作稿发布结论另用 `manage_ontology_release(op=check)` 读取。同步若选择了已发布版本，先核对同步检查返回的 `release_candidate_id` 和 `rule_version_id`，当前规则的试跑结果不会改写已发布版本的冻结快照。

样例试跑用于验证规则契约和受控样本上的执行，不保证来源数据完整、每行都能写入目标或全量业务关联都存在。每 50 条规则保存一段；中断时保留已提交段，当前未提交段回滚，不能把未完成部分说成已验证。

空表、样本值不可转换、缺少身份分量或没有关联实例等数据条件，只提示未执行、样本不足或跳过。它们既不是规则失败，也不是验证通过。参数/操作码/来源绑定等明确错误才报告规则问题。`sample_read_failed` 表示读取或响应不确定，须核对来源，不能当作空表或伪造 passed。

## 空样本诊断

当规则返回 `reason=sample_rows_empty` 时，必须以工具返回的 `diagnostics` 为准说明原因：

- `missing_datasource_id` / `incomplete_source_binding`：规则 input 来源绑定不完整，应按字段映射事实重新保存规则画布。
- `source_schema_not_found` / `source_field_not_in_schema`：规则引用的表或字段不在当前项目 Schema 中，应先修正规则来源。
- `missing_persisted_rows` / `source_table_empty` / `no_matching_persisted_rows`：当前规则来源无法读取真实样本，应根据 `available_table_row_counts` 判断是数据未持久化、源表为空还是绑定不匹配。

**空表是正常数据状态（用户口径 2026-11-06）**：`source_table_empty` / `missing_persisted_rows` 属于**数据条件**，不是规则错误，不阻断样例试跑、发布与数据同步；如实说明“样例试跑未执行（数据条件）”，不得说成“通过/OK”，也不得说成“失败/规则错误”。**不要**因此向用户索要决策（例如“先不动 / 等补数据 / 更换来源 / 明确不可映射”）：结果里已带 `sample_unavailable_mapping_definition_ids` 与 `sample_unavailable_issues`（`blocking=false`），无需处理，源表有数据后可再执行样例试跑。

不得在没有工具诊断依据时把 `sample_rows_empty` 归因为“平台抽样限制”或“样例试跑引擎限制”。文件型数据源已全量持久化时，更应优先排查规则来源绑定和字段名。
