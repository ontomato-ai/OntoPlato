# 执行本体 Action / Function

调用已经发布并绑定到 `http_api` 数据源的本体 Function 或 Action。Harness 只负责根据用户意图选择已存在的 `capability_key` 并填写输入；不得在调用参数中临时改写 `execution_binding`、URL、Header 或凭据。

## 调用条件

- 先读取本体对象详情，确认真实的 `ontology_id`、对象 `entity_key`、`function_key` 或 `action_key`，并确认能力状态为已发布/启用。
- 每次调用都必须提供明确的 `ontology_version_id`，且该 ID 必须属于当前项目、本体并已经发布；禁止传入 `latest`、空值或依赖运行时自动选择版本。能力校验、执行和审计都绑定这个不可变版本。
- `capability_kind=function` 只执行只读 GET；`capability_kind=action` 会调用外部业务系统并改变业务状态，必须提供 `inputs`，默认先返回确认请求。
- Action 确认后再次调用时传 `confirmed: true`，并沿用返回的 `idempotency_key`；不要使用未验证的令牌或重复提交同一个业务动作。
- 输入只放业务参数，例如 `record_id`、`target`、`threshold`、`stage`。绑定里的数据源、Provider、方法、路径、字段映射和响应路径是本体事实，不由模型覆盖。
- 外部请求失败时依据结构化错误判断是否可以重试；不要改用任意 URL 或脚本绕过本工具。

返回结果包含能力标识、Provider、HTTP 状态、结构化响应、记录列表和脱敏审计摘要。密码、Token、Authorization Header 不会出现在返回或审计中。
