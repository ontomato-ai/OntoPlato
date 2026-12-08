# 读取 API 接入草稿

读取当前项目的 API 接入草稿、用户提供的文档依据、候选配置、探测摘要和生命周期状态。返回内容已经脱敏，不包含认证值。

必须提供 `project_id` 和 `draft_id`。不要把 `credential_ref` 当作凭据使用，也不要把草稿直接当成正式数据源；正式提交必须使用 `commit_api_source_draft` 并经过用户确认。
