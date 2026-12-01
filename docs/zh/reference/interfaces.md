# 接入接口

要给平台内智能体、外部 Agent 或第三方应用挑选调用入口，并找到对应的接口契约时，读本页。

## 按场景选入口

| 调用场景 | 选用入口 | 接口契约在哪看 |
| --- | --- | --- |
| 在平台内运行的智能体 | 本次运行实际挂载的技能 | 对应技能包内的 `SKILL.md` 及其参考文件，里面说明了宿主上下文、输入参数和输出格式 |
| 查本体结构、跑 DSL 查询或调已发布指标 | `ontoplato-query` | [`ontoplato-query` 技能说明](../../../skills/zh/ontoplato-query/SKILL.md) 列出全部命令、底层 API 和返回结构 |
| 从外部发起自然语言问数或执行已授权动作 | `ontoplato-analyst` / `ontoplato-workflow-operator` | [`ontoplato-analyst`](../../../skills/zh/ontoplato-analyst/SKILL.md) 说明自然语言问数、派活与取回结果；[`ontoplato-workflow-operator`](../../../skills/zh/ontoplato-workflow-operator/SKILL.md) 说明查待办与执行已授权动作 |
| 用外部 MCP 客户端调用平台智能体 | 平台对外 MCP 服务 | [`ontoplato-analyst` 技能说明](../../../skills/zh/ontoplato-analyst/SKILL.md) 给出对外 MCP 服务地址、认证方式、可用工具和结果入口 |

## 直接对接本体 HTTP 接口

如果不通过技能脚本、需要直接发 HTTP 请求访问本体服务，打开 [`ontoplato-query` 技能说明](../../../skills/zh/ontoplato-query/SKILL.md)，查阅具体接口路径、请求体以及网关地址和凭据请求头约定。其他平台能力优先使用上表列出的入口，所有请求都必须带上目标域的有效凭据。

## 调用与容错约定

- **先判成功再取数**：先检查 HTTP 状态码和返回结果里的成功标志，再解析业务字段，不要把报错内容当正常结果往下传。
- **异步任务务必保留 ID**：发起异步查询或写操作时，先保存接口返回的运行 ID 或任务 ID，后续统一拿这个 ID 查状态、读结果。即使中途网络断开，也用已有 ID 继续查询，避免重复提交。
