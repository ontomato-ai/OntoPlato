# 查询与指标

需要查本体结构、用自然语言问数、调用已发布指标，或者向外部交付可追溯的数据集时，按本页选对入口。

## 按任务选查数入口

| 你要做什么 | 用哪个入口、能拿到什么 |
| --- | --- |
| 查类、属性、关系或字段样例值 | 用 [Ontology Query](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontology-query/SKILL.md)，返回当前身份有权查看的结构和样例值 |
| 用自然语言问数 | 在平台内打开 **智能体平台** 直接向对应智能体提问；需要从外部 Agent 发起派活时，见 [Ontomato Analyst 的派活与结果](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontomato-analyst/SKILL.md#standalone-delegation-and-results) |
| 复用已经发布好的指标 | 先用 Ontology Query 检索已发布指标，再带上检索返回的修订号执行；具体参数和预设参数组用法见[命令参考](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontology-query/SKILL.md#commands) |
| 交付可复现、可追溯的数据集 | 用 [Data Retrieval](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/data-retrieval/SKILL.md)，按调用者自己的权限重新执行查询并返回数据集与回执 |

## 按当前身份查结构、写查询

写查询前不要靠猜表名或字段名：先按[快速入门](../quickstart.md#discover-a-class-and-read-a-value)带上目标域凭据拉取结构，从返回结果拿到准确的类名、属性名、字段类型和直接关系，再参照 [DSL 参考](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontology-query/SKILL.md#dsl) 拼装查询。

拿到结果准备汇总前，务必核对两件事：
- **先确认查询成功且未截断**：如果结果被截断，不要直接拿截断后的数据算全量汇总，交付时要明说。
- **区分“查不到”和“报错”**：调用成功但返回空数组，说明在调用者有权访问的数据范围内没有匹配记录，不等同于底库里没有数据，也不算接口故障。

## 优先复用已有业务口径

平台用两层来沉淀计算口径：**函数（Function）** 保存具体的计算逻辑和输入输出，**指标视图（MetricView）** 在此之上补充业务含义，并管理可执行的发布修订。

准备新写一个指标计算前，先查有没有现成的：
1. 在 **本体管理器 → 能力层 → 指标视图** 和 **本体管理器 → 事实层 → 业务知识** 里核对已有口径，或直接用 Ontology Query 检索已发布指标。
2. 如果已有指标带有符合本次输入条件的预设参数组，直接选用即可，不必重复写查询。

确实需要新建指标时，从 **本体管理器 → 能力层 → 指标视图** 入手。如果由 Agent 辅助生成查询，按 [MetricView Generation](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/metricview-generation/SKILL.md) 组织逻辑并试跑，在已知数据上核对口径和结果无误后再发布。
