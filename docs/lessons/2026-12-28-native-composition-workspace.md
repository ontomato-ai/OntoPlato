# 2026-12-28 · 原生格物的多来源对象与中间表入口

- 对象来自两张表时不等于平台只支持单表。后端已有逻辑组合 `object_composition_logical.py`、物理快照 `canvas_composition_dataset.py`、`mapping_capabilities.py` 路径说明；缺的是原生格物技能与 CLI 的入口。
- 默认优先逻辑合并：不创建持久化数据源，保存合并计划、分支身份和映射；同步直接读原表。已有业务中间表或已生成快照按普通来源复用，不重复造表。只有需要固定快照或逻辑路径不支持时才显式创建物理数据源。
- 原生 `composition-preview` / `composition-save` 只是现有 `object_composition` 的薄入口；`snapshot-preview` / `snapshot-create` 复用已注册的画布组合操作。确认沿用平台本人确认：`pending_confirmation` 停止等待；`needs_confirmation` 表示旧直连映射待用户批准替换，不能自报确认重试。
- 逻辑 union 成功后 `identity_rule.strategy=multi_table_merge` 是正常结果，不能再用普通单表身份覆盖；JOIN 为 `single_table` 并保留组合血缘。
