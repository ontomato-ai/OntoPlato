# 脚本运行契约（摘要）

- 语言：python / java / javascript；Java 入口为 Main。
- 连接：发布时选择 target_ids，运行时注入 `DATAGOV_CONNECTION_<id>`；不向页面回传密码。
- 来源：只读来源通过受限代理；没有来源授权时不要假设能读任意表。
- 结果：结构化输出写 `DATAGOV_RESULT_PATH`，按 output_schema 校验。
- 日志：脱敏、上限 128KB；不要打印数据集和凭据。
- 资源：timeout_seconds、memory_mb、cpu_seconds；超出预算会被终止。
- 版本：发布后不可变；修改必须发布新版本。
