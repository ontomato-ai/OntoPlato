# 受控探测 API 数据源

使用当前项目草稿与已安全保存的凭据，通过统一 `http_api` 运行时探测通用 REST/JSON 数据源，返回连接结果、资源、Schema 与有限脱敏样本。只允许文档证明只读的查询端点，不允许任意 URL、写入操作、内网绕过或明文凭据。外部 MCP server/tool 的发现调用不属于此探测。

`project_id`、`draft_id` 必填。可选 `resource_id` 是**本次发现结果中的稳定资源 ID**，必须匹配 `resources[].resource_id`，不能传业务显示名、行 ID 或 URL。它只选择待接入范围，不覆盖候选的资源身份、显示名或请求路径；未知 ID 会报「指定资源不在接口发现结果中」。

没有 `runtime_spec.discovery` 时，先在完整候选中设置 `resource_id`（如 `645000000000000000000001`）、`resource_name`（如「客户档案」）和真实行路径 `/v3/app/worksheets/{{resource_id}}/rows/list`。缺少 ID 会回退到名称/路径，可能造成错误身份。不能通过改路径、`table_name`、`resource_variables` 或单花括号 `{worksheet_id}` 来改名。有 discovery 时，身份和名称来自发现记录的 `id_field`、`name_field`。

用户已选择单资源时，可传 `{"project_id":72,"draft_id":"draft_example","resource_id":"645000000000000000000001"}`。用户已要求全部接入时传 `select_all: true`；不要同时用单选参数表达另一范围。未选择且仅发现一个资源时自动单选；多个资源且未指定范围时不会自动全选，按用户意图确定范围后再次探测。

用 `resource_ids` 明确选择多张表，或在用户明确要求全部时使用 `select_all`。发现结果超过 50 张时只支持从当前结果选择。`resource_checks` 逐表返回 `discovered`（仅发现）、`reuse`（已有可复用绑定）、`add`（可登记）或 `blocked`（读取检查失败）。选中表逐一验证结构和受控样本。`overlaps` 标出项目已有绑定，`same_read_contract` 表示读取配置与认证值一致。失败明细含 `stage`、`upstream_code` 和用户提示。修改范围后重新探测。`probed_at` 是提交确认所依据的版本。字段 ID 与行 key 不一致时结合 `field_binding` 诊断检查 `schema.source_key_field`。

请求前的配置错误返回 `request_sent=false`、`issues[].code/path/allowed/missing_fields`；缺凭据时还返回已有键名 `available_keys` 和缺失键对应的 `binding`，不返回值。按键补充凭据或修正配置，不因缺键切换认证方式。远端失败返回 `failure_stage`、请求方法和资源身份、`retry_same_arguments=false`；按错误核对配置后再试。成功结果含 `configuration_diagnostics.resource_identity`（有效技术身份、显示名、路径及身份来源）、`resource_count` 和 `resources_truncated`。

若接口需要表级视图，优先使用有文档依据的 `runtime_spec.view_resolution` 按资源解析，行请求的视图参数留空。逐表查看 `resource_checks[].view` 和失败阶段。固定视图只用于所属表，多表共用固定视图时先调整配置或缩小选择范围。

成功后草稿进入 `ready_for_review`，仍不是正式数据源。连接成功、已选资源、真实字段结构与用户接入范围应分别核对；失败时保留草稿并据实际错误修正配置，不通过更换业务端点来修显示名。
