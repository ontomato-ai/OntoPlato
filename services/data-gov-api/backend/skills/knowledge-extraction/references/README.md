# knowledge-extraction references：阅读指引与旧章节映射

2026-11-02 Skill 瘦身：主 `SKILL.md` 从「操作手册」改为「能力说明 + 判断准则 + 常见失败 + 输出契约 + 参考索引」，
原正文的流程步骤、账本细则、流程契约、正反例与真机证据迁入本目录。**内容不丢，只换位置**。

## 体量对照（改前 → 改后）

| 文件 | 改前 | 改后 | 变化 |
|---|---|---|---|
| `../SKILL.md` | 63,822 B / 442 行 | 17,581 B / 182 行 | −46,241 B（−72.5%）、−260 行 |
| `references/` 新增文件 | — | `extraction-workflow.md`、`knowledge-flow-contracts.md`、`README.md` | 主卡移出的流程、契约与清单全部落在这里 |

改后仍略超 15KB 软上限：主卡需要同时容纳「能力说明 + 五类知识边界 + 四遍深挖 + 提问纪律/维度确认（契约测试锁定）
+ 两段式交付 + 输出契约与收尾验收」，压到 15KB 会删掉判断准则本身；因此保留 17.6KB，配合本目录承担细节。

## 旧章节 → 新位置映射

| 旧 `SKILL.md` 章节 | 新位置 |
|---|---|
| 目标 | 主卡「目的」（能力定位、与本体融合、判定权边界、文档依据、知识资产可选）+ `extraction-workflow.md` §1 |
| 开工第一件事：对齐行业素材（每一轮都做） | 主卡「多轮深挖与覆盖收敛」一句 + `extraction-workflow.md` §2（全文，含实测会话证据） |
| 范围边界（source_incremental / 只读 / 语义边界参考） | `extraction-workflow.md` §3 |
| 输入范围（数据源/文件/文档/已有知识、资料库清单、分页读、结构化文件） | 主卡「输入依据」+ `extraction-workflow.md` §4 |
| 资料在项目里 ≠ 要提取（先看用户要不要） | 主卡「适用与不适用」+ `extraction-workflow.md` §4 末 |
| 多轮深挖：不要一轮挖完（开工三步、前置必读） | 主卡「多轮深挖与覆盖收敛」+ `extraction-workflow.md` §5 |
| 第 0 遍先看一眼行业素材 | `extraction-workflow.md` §2（并入行业素材章节） |
| 账本是每一遍的出入口（含缺口游标、并行领取、候选去噪、重复裁决） | 主卡「多轮深挖与覆盖收敛」要点 + `extraction-workflow.md` §5（完整硬要求） |
| 提问纪律（三类、五条） | **主卡「抽取方案与提问纪律」完整保留**（测试契约）+ `extraction-workflow.md` §6 |
| 抽取方案要在动手前问清（目的、类别、维度、粒度） | 主卡「先问目的」+ `extraction-workflow.md` §6 |
| 维度确认（同一纪律的应用） | **主卡「维度确认（同一纪律的应用）」**（测试契约）+ `extraction-workflow.md` §6 |
| 先出草稿、确认后再入库（两段式交付） | 主卡「两段式交付」+ `extraction-workflow.md` §7（完整口径：产出目录/交付物登记/语义语料 Sheet） |
| 开工先做两件事：判资料性质、定抽取层级 | 主卡「资料性质与抽取层级」+ `extraction-level-and-corpus-types.md`（单一事实源） |
| 知识类型（对象/关系/术语/规则/流程、辅助字典、来源边界） | 主卡「知识类型与边界」+ `knowledge-flow-contracts.md` §1（完整定义） |
| 状态与本体落点（候选/已废弃/已采纳、effective_status） | 主卡「状态与本体落点」+ `extraction-workflow.md` §8 |
| 对象属性契约（name/type/必填/身份/定义） | 主卡「输出与交接」一句 + `knowledge-flow-contracts.md` §2（完整字段契约） |
| 业务流程契约（目的、语义来源、泳道、节点、合格/不合格、正反例、流程→资产映射、定向更新） | 主卡「输出与交接」一句 + `knowledge-flow-contracts.md` §3（全文） |
| 关系谓词命名 | 主卡「知识类型与边界」关系条 + `knowledge-flow-contracts.md` §4 |
| 业务问题抽取边界 | 主卡「交接」一句 + `knowledge-flow-contracts.md` §5（完整边界，正规问题生成见 `business-question-generation`） |
| 来源与业务概念边界（四种对齐面、粒度、独立对象、复用/基数、Schema 与样本） | 主卡「知识类型与边界」末段 + `knowledge-flow-contracts.md` §6（全文）+ `semantic-boundary-patterns.md`（案例） |
| 语义去重 | `knowledge-flow-contracts.md` §7 |
| 可用能力（读取覆盖、账本读写、草稿交付、保存/更新/删除、刷新索引） | `extraction-workflow.md` §9 |
| 收尾验收（四步、三种不许说完成） | 主卡「输出与交接」+ `extraction-workflow.md` §10（完整口径） |
| 参考（每轮必读两份 + 语义边界案例） | 主卡「参考索引」+ 本文件 |

## 本目录文件用途

| 文件 | 解决什么问题 | 什么时候读 |
|---|---|---|
| `extraction-level-and-corpus-types.md` | 资料性质分型（六型 + 别名映射）、抽取层级（类型 vs 个体）、专名与术语边界、五类不是必交清单、小说正反例、开工自查 | **每轮必读**（单一事实源） |
| `deep-mining-loop.md` | 四遍法、覆盖账本、差集口径、收敛判据与预算、N 份资料统筹与增量续挖、维度确认与反模式 | **每轮必读** |
| `extraction-workflow.md` | 开工三步与输入面事实、行业素材对齐、范围与输入、账本完整硬要求、抽取方案与维度确认、两段式交付全文、语义语料 Sheet、状态与落点、可用能力、收尾验收 | 规划本轮、跨轮续挖、需要操作口径时 |
| `knowledge-flow-contracts.md` | 知识类型完整定义、对象属性契约、业务流程契约（泳道/节点/流转/合格标准/正反例/流程→资产映射/定向更新）、关系谓词命名、业务问题抽取边界、来源边界、语义去重 | 建对象/属性/关系/流程候选，或需要逐字段契约时 |
| `semantic-boundary-patterns.md` | 一个来源一概念/多概念/多源合并/关系事件事实的详细案例 | 专项检查语义边界、或现有依据无法确定边界时 |

> 阅读方式：主卡规则与当前依据足够时不读 reference；需要时按索引只取相关小节，不整目录通读。
