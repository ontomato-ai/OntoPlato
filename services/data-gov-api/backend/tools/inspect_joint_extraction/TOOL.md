# 预检或试抽联合抽取

按商机、工单等业务键联合读取主表、明细或中间表，判断证据是否够用，查看抽取值和字段引文。

- `mode=preflight` 只校验计划、字段授权及连接器能力，返回分页方式、范围、读取策略和可执行的试抽参数。
- `mode=trial` 每张物理表有限读取，默认试算 3 个业务组。查看 `sample` 中的字段及 `__field_evidence`，结合 `source_coverage` 和 `group_reviews` 判断完整性。试抽不登记数据集，不提供可发布指纹。
- 主表的 `group_window` 放在 `joint_extraction` 内，用于选择发生过活动的业务组；角色的 `time_window` 只限制其证据。按业务键限定范围用 `group_keys`。中间表作为一个角色，后续角色以其为 `parent_role`。
- `instance_derivation.extraction` 可以引用 `rule_version_id`，也可直接填写主表的 `input_fields` 和输出 `fields`。两种形式都要提供 `outputs`（结果列名 → 字段 attribute）。字段说明写在 `extraction_instruction`。多个字段可分别声明类型和取证角色。
- 例如对象数组可声明 `{"attribute":"products","type":"array","extraction_instruction":"提取原文提到的产品代码","value_schema":{"type":"array","items":{"type":"object","properties":{"code":{"type":"string"}},"required":["code"]}}}`。纯数组将 items 改为标量类型。每个成员值的引文带有相对该字段的 JSON Pointer，空数组也要有上下文证据。
- 正式执行使用 `apply_datasource_operations` 的 `start_joint_preparation`，复用相同计划并提供请求幂等键。实际可写范围和产物以作业回执为准。查看既有结果时按结果键筛选，保留业务列及 `__field_evidence`，可以直接核对引文、逻辑路径、原表、行键和字段。
