# 配置质量身份键

确认数据源某张表的业务键，或明确该表不参与身份/唯一性校验。这是「可识别性/唯一性误报」的治本手段：确认业务键后，重新评估会把它作为身份依据计分；排除后，该表不再产生「缺少稳定记录标识」这类身份发现。

- `op=set_identity_key`：需要 `datasource_id` + `table_name` + `field_names`（真实存在于该表 Schema 的字段名）。写入后触发该表行合成身份字段（`__datagov_row_key`）的后台重算。
- `op=exclude_from_identity_check`：需要 `datasource_id` + `table_name`。该表在可识别性画像中标记为「已排除身份校验」，不再产生身份类质量发现。
- `reason` 建议填写并写入留痕；配置后重新运行质量画像（`investigate_data_quality` / `start_quality_run`）验证身份发现是否按预期消除。
