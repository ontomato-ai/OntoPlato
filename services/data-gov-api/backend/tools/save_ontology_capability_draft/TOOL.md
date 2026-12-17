# 保存本体能力草稿

在用户明确确认后保存一个 Action/Function 草稿。此 Tool 只允许保存 `draft` 状态，不会激活、发布、生成代码、创建权限或执行外部系统；发布必须由本体版本发布门禁完成。

调用前必须先使用 `validate_ontology_capability`。保存时 Tool 会暂停并向用户请求确认；未确认时不写入能力事实。
