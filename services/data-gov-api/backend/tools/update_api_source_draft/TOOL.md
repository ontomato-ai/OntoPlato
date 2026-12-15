# 更新 API 接入候选

更新当前项目的通用 REST/JSON API 数据源草稿；服务端校验项目归属并脱敏，不创建正式 Provider 或数据源。`project_id` 与 `draft_id` 必填。传入的 `candidate_spec` 会整份替换旧候选，不是浅合并或递归合并；省略该参数才保留旧候选。局部更名时先回读当前草稿，在完整候选中只修改显示名再提交，保留认证、分页、资源发现和字段结构等配置。外部 MCP server 的工具发现/调用是另一种能力，不能把 MCP endpoint、tool 名或 JSON-RPC 方法当成 REST 数据资源配置。

## 参数语义

- `project_id` 是项目边界，`label` 是草稿/候选提供方名称；它不是资源表显示名。`conversation_id` 可关联会话；`source_materials` 保存材料，`evidence` 保存依据。
- `candidate_spec.runtime_spec` 承载 `base_url`、`resource_path`、方法、认证、请求参数、分页、资源发现和字段结构请求；不能平铺到 `candidate_spec` 顶层。
- `runtime_spec.resource_id` 是远端资源稳定身份，`resource_name` 是业务显示名，`id_field` 是行记录身份字段，三者不同。没有 `discovery` 时显式设置资源 ID 和名称；否则身份会回退到名称或路径。有 `discovery` 时身份和显示名分别取发现记录的 `id_field`、`name_field`。
- `resource_path` 是行读取端点，必须保留文档定义的方法与路径。资源替换用 `{{resource_id}}`；单花括号 `{worksheet_id}` 不会自动替换。`table_name`、`resource_variables` 不是资源改名配置。给表改显示名只改 `resource_name`，不改稳定 ID、路径或方法；发现模式的名称来自远端发现结果。
- `discovery` 描述业务表/集合清单请求（`path`、`method`、`record_path`、`id_field`、`name_field`），不能把应用/组织清单当业务表。`schema` 描述按资源取字段的请求，其路径同样用 `{{resource_id}}`。字段稳定 ID 与行数据 key 不同，应声明 `schema.source_key_field` 并核对探测字段绑定诊断。
- `pagination.mode` 仅有 `none`、`page`、`offset`、`cursor`。远端参数叫 `page_number` 时写 `mode: "page", page_param: "page_number"`，不能写 `mode: "page_number"`。GET 自动注入 query，其余方法注入 body；显式分页模板优先。页码从 1、offset 从 0 开始；总数和下一游标分别由 `total_path`、`next_cursor_path` 读取。
- `candidate_spec.form_schema` 与 `runtime_spec` 同级，形状为 `{"fields":[字段对象]}`；`fields` 是数组。字段 `key` 是小写字母开头、长度 3–100 的小写字母/数字/下划线标识，和安全保存凭据的键、模板 `{{key}}` 一致；不是 HTTP header 名。`binding` 才是请求落点，如 `headers.HAP-Appkey`。密钥声明 `secret`/`write_only` 或 password 控件，并提供 binding；真实值只通过安全凭据能力保存。

## 单资源示例（仅模板，无真实密钥）

```json
{
  "project_id": 72,
  "draft_id": "draft_example",
  "label": "业务 API",
  "candidate_spec": {
    "runtime_spec": {
      "base_url": "https://example.com",
      "resource_id": "645000000000000000000001",
      "resource_name": "客户档案",
      "resource_path": "/v3/app/worksheets/{{resource_id}}/rows/list",
      "method": "POST",
      "record_path": "data.rows",
      "id_field": "rowId",
      "auth": {"type": "signature", "mode": "static"},
      "headers": {"HAP-Appkey": "{{app_key}}", "HAP-Sign": "{{sign}}"},
      "pagination": {"mode": "page", "page_param": "pageIndex", "page_size_param": "pageSize", "total_path": "data.total"}
    },
    "form_schema": {"fields": [
      {"key": "app_key", "label": "AppKey", "control": "password", "secret": true, "write_only": true, "required": true, "binding": "headers.HAP-Appkey"},
      {"key": "sign", "label": "Sign", "control": "password", "secret": true, "write_only": true, "required": true, "binding": "headers.HAP-Sign"}
    ]}
  }
}
```

多资源可在上述 runtime_spec 中声明 `"discovery":{"method":"POST","path":"/v3/app/worksheets/list","record_path":"data","id_field":"id","name_field":"name"}`；字段请求可声明 `"schema":{"method":"GET","path":"/v3/app/worksheets/{{resource_id}}","record_path":"data.fields","id_field":"id","name_field":"name","type_field":"type","source_key_field":"alias"}`。路径、属性名与认证以实际文档及响应为准，示例不是厂商默认值。

`label` 可单独更新草稿名称；`source_materials`、`evidence`、`probe_summary` 传入时各自整份替换，省略则保留。不得手工伪造探测成功或选中资源。`status` 只能设为 draft、cancelled 或保持当前值；探测与正式提交负责推进其他状态，已提交草稿不能回退。配置修改后的有效性须由真实探测结果判断，不能仅依赖旧摘要。
