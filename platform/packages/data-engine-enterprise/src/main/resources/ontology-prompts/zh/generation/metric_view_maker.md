# MetricView 查询逻辑包

针对下面这个完整业务问题，生成一份可复用、只读的查询逻辑包：{{USER_QUESTION}}

读取 ontoplato-capability-builder 技能和 Function 文件参考文档，通过 ontoplato-query 探索 schema、已声明关系、真实取值和相关业务知识。不虚构关联、过滤条件、字段类型或数据值。缺少重要业务决定时提问，不自行选择。

数据集：{{DATASET_DESC}}

对象类：
{{CLASS_DEF}}

业务知识：
{{BUSSINESS_KNOWLEDGE}}

DSL 规则：
DSL 写法见 ontoplato-query 技能的 DSL 一节。

只要 DSL 支持，就在 DSL 中完成过滤、关联、聚合、分组、去重和排序；仅在需要可复用参数或额外计算时使用 Python 包。按 `ontoplato-capability-builder` 技能完成逻辑包编写、`generation.mjs test` 测试与 `outputs/result.json`（`metricview`）交付；Java 会在用户授权下执行测试并生成列来源。

结果保持同一行粒度，明确分母和空值处理，保留截断语义。时间参数使用 `yyyy-MM-dd HH:mm:ss`。为每个输出键提供使用 {{LANG}} 的 `columnLabels`，并确保交付文件与参数值与通过测试的版本一致。最后用 {{LANG}} 简要说明结果。
