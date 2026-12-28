# 2026-12-28 · 原生格物的多来源对象与中间表入口

- 对象来自两张表时不等于平台只支持单表。后端已有逻辑组合 `object_composition_logical.py`、物理快照 `canvas_composition_dataset.py`、`mapping_capabilities.py` 路径说明；缺的是原生格物技能与 CLI 的入口。
- 默认优先逻辑合并：不创建持久化数据源，保存合并计划、分支身份和映射；同步直接读原表。已有业务中间表或已生成快照按普通来源复用，不重复造表。只有需要固定快照或逻辑路径不支持时才显式创建物理数据源。
- 原生 `composition-preview` / `composition-save` 只是现有 `object_composition` 的薄入口；`snapshot-preview` / `snapshot-create` 复用已注册的画布组合操作。确认沿用平台本人确认：`pending_confirmation` 停止等待；`needs_confirmation` 表示旧直连映射待用户批准替换，不能自报确认重试。
- 逻辑 union 成功后 `identity_rule.strategy=multi_table_merge` 是正常结果，不能再用普通单表身份覆盖；JOIN 为 `single_table` 并保留组合血缘。
- 原生逻辑 UNION 不能复用仅限同源 PostgreSQL 的快照预览。它只按当前项目范围校验跨来源表、业务键、转换规则和映射影响，不读取数据行；JOIN 保留有预算的只读执行预览。
- 原生逻辑组合的 `preview_plan_digest` 不是批准：保存端同时需要平台确认签名，并在事务中重验同一预览影响；旧映射待替换时不会提前保存布局。
- 发布执行校验只将血缘和 `source_constants` 一致的逻辑 UNION `composition_source` 视为虚拟身份输入；不要伪造物理列，实际来源表和各分支业务键仍必须存在。
- 原生组合写入须在自动模式下也等待本人确认；手动画布复用同一个平台确认，避免两次弹窗。物理快照请求的项目 ID 只放查询参数，严格请求体不接受该字段；创建快照不接管对象映射。
