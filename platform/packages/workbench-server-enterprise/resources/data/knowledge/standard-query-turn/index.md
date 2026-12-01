# 业务数据取数

本主题覆盖一个业务问数从智能助手发起取数，到数据集被接受、回复引用该数据集的过程。

## 问题怎样变成数据集

1. 智能助手通过原生 `agent` 通道启动本体服务拥有的取数员一次，并在同一轮用 `ontology-query` 的 `recall-metrics` 召回已发布指标。只有指标定义和参数能在同一总体口径上回答该问题时，才执行该指标。
2. 取数员探索本体、业务知识和数据，然后提交正式输出配方。现行配方可引用查询逻辑包、指标、直接 DSL 或 Python 协议输出。本体服务按适用用户权限执行配方，并记录执行回执。
3. 本体服务只接受字节内容符合已受理输出摘要和回执的数据集产物。取数结束后，运行时把已接受数据集只读映射到智能助手会话的 `outputs/agents/<taskId>/` 下，并用取数员最终回复唤醒智能助手。智能助手按该回复作答，并展示自己所依赖的数据集。

实现入口包括 `agent-skills/ontomato-analyst-assistant/SKILL.md`、`agent-skills/ontology-query/scripts/ontomato.mjs`、`packages/data-engine-core/src/main/java/io/ontomato/dataengine/service/agent/OntologyRetrievalService.java`、`service/QueryOutputService.java`。

## 证据去哪里看

| 现象 | 对照证据 |
| --- | --- |
| 取数没有启动，或回答了另一个问题 | 用户原始问题、智能助手的原生委派输入、取数轮已受理输入、运行状态、停止原因和受理错误。 |
| 已发布指标结果出乎意料 | 指标 ID 和修订、预设或显式参数、已发布查询逻辑包或程序定义、执行输入摘要、总体范围。 |
| 探索已经出行但智能助手没收到数据集 | 正式输出状态和错误、执行回执、输出摘要、已接受数据集产物 ID，以及 `outputs/agents/<taskId>/` 下的运行时映射。 |
| 回复和数据不一致 | 回复引用的确切已接受数据集：列、行、来源分析、假设、截断、范围和回执。 |
| 怀疑查询执行或 DSL 形状 | 产物中的配方或查询逻辑包、可见元数据、权限范围、适配器错误，以及窄只读复核查询。 |

使用运维证据入口，而不是根据页面文字重建链路：先解析目标，读工作台和本体服务两边的运行时运行与产物，再按已建立的窗口查服务日志。出现脱敏值时见 [结果出现脱敏占位符的机制分流](../infrastructure-and-runtime-prerequisites/desensitized-placeholder-mechanism-triage.md)。
