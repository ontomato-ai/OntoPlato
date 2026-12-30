# gewu-ontology-modeling references：阅读指引与旧章节映射

2026-11-02 Skill 瘦身：主 `SKILL.md` 从「操作手册」改为「能力说明 + 判断准则 + 常见失败 + 输出契约 + 参考索引」，
原正文的清单、阶段说明、门禁细节、正反例与真机证据整段迁入本目录。**内容不丢，只换位置**。

## 体量对照（改前 → 改后）

| 文件 | 改前 | 改后 | 变化 |
|---|---|---|---|
| `../SKILL.md` | 78,928 B / 464 行 | 18,843 B / 190 行 | −60,085 B（−76.1%）、−274 行 |
| `references/` 新增文件 | — | `modeling-workflow.md`、`decision-tables.md`、`modeling-invariants.md`、`writing-and-output.md`、`README.md` | 主卡移出的细节全部落在这里 |

改后仍略超 15KB 软上限：`backend/tests/unit/test_ontology_modeling_contracts_in_skill.py` 强制要求「四类契约
（问题契约六要素 / 关系契约 / 业务度量口径 / 交付前自检正反例）与五类形态决策表」必须留在**主卡正文**（不允许只放
reference），这部分本身约 8KB；再叠加 frontmatter 与固定章节，15KB 无法在不破坏绿测的前提下达到，故取 18.8KB
（已把其余全部清单、阶段与案例移出主卡）。

## 旧章节 → 新位置映射

| 旧 `SKILL.md` 章节 | 新位置 |
|---|---|
| 定位与目标（开工顺序、逐批 handoff） | 主卡「目的」+ `modeling-workflow.md` §1 |
| 开工第一件事：对齐行业素材（每一轮都做） | 主卡「输入依据」末段（一句）+ `modeling-workflow.md` §2（全文，含真机会话证据） |
| 输入与依据 | 主卡「输入依据」+ `modeling-workflow.md` §3 |
| 建模与深挖是融合的，不是流水线（可以边建模边深挖） | 主卡「目的」文档/知识资产能力说明 + `modeling-workflow.md` §3 |
| 指标口径（覆盖率 / 处置率 / 属性映射率） | 主卡「输出与交接」一句 + `writing-and-output.md` §1（全文） |
| 业务度量口径（measure contract） | **主卡「判断准则 · 业务度量口径（measure contract）」完整保留**（测试契约） |
| 建模模式（无源 / 直映 / 三种驱动 / 两条路径） | 主卡「判断准则 · 建模模式」（压缩）+ `modeling-workflow.md` §4（完整判定） |
| 核心原则（每次必守红线，12 条 + 各条细则） | 主卡「判断准则 · 对象边界与身份」保留不变量与四类契约 + `modeling-invariants.md` §0（逐条完整判据与真机证据）+ `principles.md`（12 条原则案例/设计哲学） |
| 数据形态 → 必做决策（1~5 五类表） | 主卡「判断准则 · 数据形态 → 必做决策」保留 H2/五小节与关键信号码、默认口径（测试契约）+ `decision-tables.md`（完整五张表、全部信号码、拆对象四条件、拿不准口径） |
| 建模方法论 · 表多/字段多时必须分批读结构 | `modeling-workflow.md` §5（含 2026-10-15 / 2026-11-02 真机数据）；主卡「常见失败」保留结论 |
| 建模方法论 · 规模建模计划文件 | `modeling-workflow.md` §5 末（计划文件章节，模板仍指向 `templates/modeling-plan.md`） |
| 建模方法论 · 第 0 阶段：业务就绪体检 | 主卡「目的 · 建模前置引导」（结论）+ `modeling-workflow.md` §6（体检项、三档结论、三条纪律） |
| 建模方法论 · AI 建模引导 | `modeling-workflow.md` §7（四维依据盘点、行业素材对齐、候选草图） |
| 建模方法论 · 开工先扫一遍（确定性扫描） | `modeling-workflow.md` §8 + `scope-prescan-signals.md`（信号码判据） |
| 建模方法论 · 主线：渐进式建模 | `modeling-workflow.md` §9（锚点→外扩→关系探测、对象簇） |
| 建模方法论 · 判断与搬运分开（草稿→编译→落库） | `modeling-workflow.md` §10 + `modeling-draft-contract.md`（草稿体/错误码/diff） |
| 建模方法论 · 关系发现三阶段、每圈只做本批闭环 | `modeling-workflow.md` §11 |
| 建模方法论 · 分域 | `modeling-workflow.md` §12 + `domain-modeling-detailed.md` |
| 建模方法论 · 依据探索（分页、真实值、长文本处置、中间产物、子代理委派） | `modeling-workflow.md` §13 |
| 建模方法论 · 人机协同闭环门禁（节奏/范围/长文本/逐阶段/一键/阶段校验范围） | 主卡「判断准则 6 · 人机协同与提问纪律」（三类 + 五条 + 门禁分寸，测试契约）+ `modeling-workflow.md` §14（逐项完整口径） |
| 建模方法论 · 增量引导 | 主卡「判断准则 7」+ `modeling-workflow.md` §15 |
| 建模产出（审计留痕，随写入增量落库） | `writing-and-output.md` §2（写入载荷带决策、显式矩阵的边界） |
| 质检与自纠正（独立评审、各类问题修法） | `writing-and-output.md` §3（全文）+ 主卡「常见失败」 |
| 交付前自检（正反例，交付/收口轮做一次） | **主卡「常见失败 · 交付前自检（正反例…）」保留可核对项**（测试契约）+ `writing-and-output.md` §4 |
| 与其他 Skill/功能的关系 | 主卡「输出与交接」+ `writing-and-output.md` §6（完整交接说明） |
| 按需参考资料 | 主卡「参考索引」+ 本文件（阅读指引） |
| 可视化边界 | 主卡「输出与交接」末条 + `modeling-workflow.md` §16 |
| 输出（阶段收口/交付、按任务边界校验、最终回复） | 主卡「输出与交接」+ `writing-and-output.md` §5（完整口径） |

## 本目录文件用途

| 文件 | 解决什么问题 | 什么时候读 |
|---|---|---|
| `modeling-workflow.md` | 方法论全流程：开工、行业素材、模式、分批读结构、计划文件、业务就绪体检、AI 引导、前置扫描、渐进主线、草稿编译、关系发现、分域、依据探索、子代理、人机协同门禁、增量、可视化 | 开工规划、跨轮续接、不确定下一步怎么推进时 |
| `decision-tables.md` | 数据形态 → 必做决策完整五张表、拆对象四条件、拿不准口径 | 遇到具体结构形态（视图/分区/历史/宽表/码表/软删除/连接表等）先查表 |
| `modeling-invariants.md` | 核心原则完整判据、问题契约、身份证明边界、关系物化与连接证据、知识层落点、提问纪律、字段映射分层、写入分批、长文本落地 | 要深入判断某条红线、或主卡压缩表述不足以裁决时 |
| `writing-and-output.md` | 指标口径、决策留痕、质检与自纠正、交付前自检、校验/发布边界、与其他 Skill 交接 | 收口、交付、发布前核对，或需要完整输出口径时 |
| `principles.md` | 12 条核心原则完整案例、设计哲学、质量观察维度、反模式 | **每次建模前通读** |
| `modeling-draft-contract.md` | 声明式草稿体、编译诊断错误码、diff 与落库门禁 | 要成批写入本体、或读编译报错时 |
| `scope-prescan-signals.md` | 前置扫描信号码判据、阈值与边界 | 开工盘点依据、判断某张表为什么被标出时 |
| `id-generation-strategy.md` | 身份与关系物化案例（联合键/代理键/文档概念） | 身份策略与 join 键不清晰时 |
| `object-modeling-detailed.md` | 对象与属性专项（枚举值域、16 条方法约束、完成标准） | 对象边界复杂、身份或枚举格式不确定时 |
| `relationship-modeling-detailed.md` | 关系专项（谓词门禁、物化规则、8 条有效关系门禁、复杂度软门禁） | 关系判断复杂、谓词歧义、物化失败或图过密时 |
| `relationship-method.md` / `relationship-building-guide.md` | 关系方法卡与案例（强弱、方向、谓词、复杂度自查） | 关系强度/方向/谓词拿不准时 |
| `domain-modeling-detailed.md` | 业务域划分（最小必要分域、高内聚低耦合、跨域交联） | 分域复杂、对象多、域边界模糊时 |
| `domain-driven-modeling.md` | 无源建模（纯语义本体 / 合成结构骨架）完整契约 | 没有源数据、或用户要造数/可同步时 |
| `quality-checklist.md` | 提交前质量核验清单（结构/字段/语义/一致性四层） | 收口前核对时 |
| `object-indicator-decomposition.md` | 对象、指标、事实与规则拆分，问题覆盖验证 | 指标承载与问题拆解拿不准时 |
| `text-structuring-methodology.md` | 长文本结构化：文本定性、维度族、候选推荐、提问方式 | 处理长文本列、给用户推荐抽取维度时 |
| `ontology-guided-retrieval.md` | 本体引导的检索与抽取（本体→抽取/检索、生成→本体校验） | 证据不足要回原文、或把抽取产物接回本体时 |

> 阅读方式：主卡规则与当前依据足够时不读 reference；需要时按索引只取相关小节，不整目录通读。
