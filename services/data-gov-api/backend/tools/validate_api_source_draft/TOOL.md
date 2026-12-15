# 校验 API 接入候选

按 `project_id`、`draft_id` 读取当前项目草稿，检查候选 `runtime_spec.base_url`、`runtime_spec.resource_path`、安全认证引用与成功探测摘要（`probe_summary.connected`），返回 `valid`、`issues`、当前 `status`。例如 `{"project_id":72,"draft_id":"draft_example"}`。本工具不接收 candidate_spec，也不更新候选、执行 HTTP 探测或创建正式 Provider/数据源。

同时预检分页枚举、模板语法、资源参数和连接参数表单，检查所需凭据键及已选资源范围；`configuration_diagnostics` 给出问题路径、合法值、缺失键与请求落点，只返回键名、不返回凭据值。修改候选会使旧探测失效，须重新探测。此检查不执行网络请求，也不证明全量分页、字段结构或增量同步能力，不能手填摘要或状态来替代探测。

纠错时按创建/更新工具的参数契约提供完整候选：资源稳定身份 `resource_id`、业务显示名 `resource_name`、真实行路径 `resource_path` 各有用途；路径模板使用 `{{resource_id}}`，更名不改端点。分页模式仅 none/page/offset/cursor，表单为 fields 数组、凭据键与 HTTP header 名各自声明。外部 MCP 能力配置不属于此 REST/JSON 数据源草稿校验。
