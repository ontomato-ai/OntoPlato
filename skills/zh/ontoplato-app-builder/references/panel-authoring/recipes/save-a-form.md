# 保存表单

`ObjectForm` 投影要么有自己的保存操作，要么由同级成员的写操作经该同级放置的 `operationDrafts` 提交它的草稿；`config.actions: "none"` 的只读表单也一样。表单自带保存时：
- `platform:*` 类型绑定该类型声明的 `form.save` 操作（如 `platform:AgentDefinition.save`）。
- 客户本体 `ObjectType`（如 `Student`、`Order`）绑定已发布的写 `Action`：编辑用有目标 `Action`（从对象输入 `target` 读取 `form`），新建用顶层无目标 `Action`（`target: { source: "none" }`，从类型读取 `createForm`）；参数名与表单属性名不同时用 `{ "formField": "/pointer" }` 或 `{ "formFields": { ... } }` 接线（见[客户 `ObjectType` 表单与无目标动作](customer-object-forms-and-actions.md)）。

由父对象决定的字段用 `config.fixedFields` 固定，键为属主的 JSON Pointer 路径。每个值为 `{ "state": "<字段>" }`（可加 `"path": "/primaryKey"` 取该状态值的一部分）或 `{ "literal": 值 }`。表单把这些字段显示为只读，并在平台表单保存时一并提交；客户 Action 则经参数接线取值。

保存/放弃栏（`config.actions`、`usePanelFormDraft`）、分区（`presentation`、`groups`、`<object-form-fields>`）与 `saved` 事件见 `sdk read docs/components/ObjectForm.md` 与 [RUNTIME.md](../RUNTIME.md)；属主声明的 `submitOn` 见 [FIELDS.md](../FIELDS.md#form-controls-and-operation-inputs)。`@saved` 中依靠 SDK 自带的保存反馈，不要再发一次成功 `notify`。
