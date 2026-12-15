# 校验建模阶段完成度与来源关系

运行关系校验时，使用 `validation_scope=relationship` 和待检查的 `relationship_keys`。平台直接读取项目来源、按已保存的端点身份和连接规则生成受控样本证据，适用于同表拆分、跨表和中间表。无需配置同步目标或发起数据同步。`ensure` 返回任务后用 `status` 回读，以每条任务的实际回执解释覆盖和冲突。

`check_scope=sample` 核查受控样本。若需查明全批基数冲突，选择 `check_scope=source_audit`，在后续 `status` 查询中保留相同范围。查看 `source_audit` 的已读行数、不同端点对数、冲突方向和示例。`unverified` 表示证据不足，不能据此确认基数正确。

每条关系的 `cardinality_assessment` 给出证据范围、结论和反例。样本未见冲突只说明本次样本。发现冲突时，依据受约束的一端和两个不同对端解释原因，核对身份粒度和连接条件；关系定义可先发布。已有任务用状态查询复用回执，只有需要新的读取窗口时才重新核验。

同步批次已经记录的身份冲突可从同步运行读取批次、对象分类计数和明细。复核修改后的工作稿时，传 `validation_scope=identity` 和 `entity_keys` 指定受影响对象。校验检查当前绑定的同表直接来源字段，派生值及跨来源规则的输出以规则试跑或同步结果为准。

**阶段收口/发布前自查**建模完成度（分阶段中期不要跑；写工具已自动登记变更集，不需要为了提交而跑）。从结构化事实源确定性校验本体核心、映射、问题验证、质量或应用准备是否闭环。关系检查会登记任务和证据。语义质量由 Harness Agent 基于依据判断。

## 校验范围

- `ontology_core`：检查依据快照、对象/属性/关系/业务域、身份规则、双向镜像边、孤立对象闭环、文件型已持久化行中同一物化身份下对象属性是否冲突、依据明确的低基数枚举属性说明、必要字段映射、知识引用和变更集。在线数据源需要深扫时，用本工具 `validation_scope=identity`（不再单独暴露旧分项工具）。
- `mapping`：检查 ready 规则画布、可执行映射规则、必要执行参数和 LLM 结构化输出承载。`passed` 和 `blocking_issues` 只描述映射规则本身；上游本体限制单独放在 `upstream_blocking_issues`，不会把已经完成的规则生成误判为失败。
- `question_validation`：展示业务问题、验证结果和结构化问题引用的实际缺口。
- `quality`：展示已持久化质量发现和相关校验结果。
- `application`：累计检查前述阶段及问数语义准备；外部发布与同步仍由数据同步模块负责。
- `identity`：逐对象检查实例身份规则（仅在写工具 `auto_validation` 报冲突、需要深扫在线源或复核历史增量时用）。阶段校验报告已声明规则的问题与待补的执行条件。缺少物理身份仅影响该对象及依赖它的关系实例写入，本体定义可独立保存和发布。禁止用虚构规则补齐阶段报告。
- `relationship`：读取或发起已保存关系的后台样本检查。保存会自动派发。传 `relationship_keys`，用 `relationship_check_action=status` 读取任务与已有证据，`ensure` 可在无当前任务时提交，`retry` 用于明确可重试的检查。已排队和运行中的任务只需回读结果。预算不足时报告实际来源、覆盖限制及已获得的证据。

调用时必须显式传 `validation_scope`。按所选阶段报告缺口，保留已保存的语义定义和部分建模成果。`selected_scope_ready`、`selected_scope_blocking_issues` 和 `selected_scope_warnings` 是本次所选范围的权威结论。`mapping_rules_ready` 表示规则产物本身是否完整，`mapping_ready` 保留从本体核心到映射阶段的累计就绪状态；`cumulative_blocking_issues` 用于展示累计门禁，不得反向覆盖本轮映射规则结论。工具不创建审批状态，工具通过也不代表业务语义天然正确。

`source_field_coverage_incomplete.details` 里同时给出 `source_field_coverage_rate`（`mapped/total`）和 `source_field_disposition_rate`（`handled/total`，`handled=mapped+ignored+unresolved+hidden`）。前者才是字段覆盖率；`modeled_rate_internal` 是门禁内部口径，含 ignored，不能当建模覆盖率。`ignored_fields` 只提高处置率，不提高覆盖率，也不能替代补属性/跨对象映射。

当返回 `enum_value_domain_description_incomplete` 时，主 Agent 应直接依据 `details.examples` 中的 `evidence_scope` 和 `values` 调用 `upsert_ontology_attributes` 修正 `description`：完整值域写“可选值/值域”，有限样本写“样本值”。**同一轮内把可自动修复的项累计改完再重跑一次**，不要每改一条就重跑；不要在中批次轮为了“看看完成没有”而预跑本工具。该问题有现成依据可自动修复，不进入审批、确认或人工复核状态。

双向关系门禁只阻断 A→B 与 B→A 的反向镜像边，不会把同方向的不同业务谓词误判为双向重复；同义重复、弱语义和可推导关系仍由语义质检清理。

未连边对象属于 `ontology_core` 阻断项。仍保留的对象只能使用 `keep_as_independent_master`，并提供 `closure_target`、`independence_basis`、`evidence_sources_checked`、`evidence`、`expected_relationships` 和 `missing_evidence`；其他闭环决策必须先完成对应结构变更。

## 分域判据（原 validate_ontology_domains 工具已删除，口径并入本工具）

- 分域目标是**高内聚、低耦合**，不是把对象平均摊开；
- **不能把对象都分进去了视为业务上合理**：本工具只能发现空域、未分域、重复域、英文域名、过小域、单域过载这类确定性缺陷，业务边界仍由建模者判断；
- 对象少于 6 个、单一业务闭环或依据不足时，最小必要分域可以是单域、复用已有域或不新增域。

## 字段覆盖口径（全平台唯一权威口径）

按业务目的选用源字段覆盖诊断，汇报时注明所选数据源、表、字段和指标分母。覆盖率用于报告进度和定位缺口。未处理的范围外来源或字段可保留，缺失或冲突映射按最小受影响执行单元报告：

| 覆盖终态 disposition | 含义 | 是否阻断完成 |
|---|---|---|
| `mapped` | 有正常映射（status=NULL） | 否 |
| `ignored`（含 hidden） | 字段级忽略处置（status=ignored + reason） | 否 |
| `unresolved`（依据不足） | 已记录 reason 的依据不足处置，handled 但非 modeled | 否；仅表示该字段未建模 |
| `unhandled` | 无映射/忽略/依据不足记录 | 否；提示按需记录去向 |
| `synthetic` | `__datagov_row_key`/`__datagov_join_*` 平台合成列 | 不进入覆盖分母，非阻断 |

- 字段清查的 `valid` 是库存覆盖指标，不是阶段通过条件。`valid = (modeled >= total) 且 (handled >= total)`；`unresolved` 只计入 handled 不计 modeled，所以“handled 已全量但仍有依据不足字段”时 valid 仍为 false。
- `stale_resolved_field_count` 是已被映射覆盖的历史僵尸行，会在下次写入时被 supersede 自动清理，不构成真实缺口。


## 调用时机（按任务边界，不是每轮必跑）

- **小改动/单点修复**（改一个属性、补一条映射、改关系名/描述）：做完写入并回读即可，不必调用本工具；
- **分阶段建模中间轮**：只要求本批结构、身份、关系、映射自洽（读写入返回的自动校验/确定性编译结果），不要求调用全量完成校验；
- **阶段收口/交付**：调用一次当前范围即可，不要把后续阶段要求塞进本轮，也不要求"整个项目一次建完整"；
- **用户问"能不能发布/还差什么"**：不要用本工具的 `passed` 回答，改读页面同口径的发布检查/发布预检结论（见下）。

## 发布检查口径（2026-11-07 收敛为「一个口径」）

- 本工具给的是**阶段性结论**：`passed` 只表示**所选建模阶段范围**完成，**不是完整的本体发布检查**，**不等于"可以发布"**；
- 「能不能发布 / 发布检查还有没有阻断」只有**一条权威口径**：与页面「发布检查」TAB、本体发布弹框**逐条一致**的发布检查（同一实现 `/governance-todos` 聚合）。**优先调用 `manage_ontology_release`（`op="check"`）**读取，如实转述 `can_publish` 与阻断明细；
- 本工具结果里的 `publish_ready` 就是那个权威结论；`publish_gate` 内嵌**同一份逐条清单**：
  - `publish_gate.can_publish` 才是"能不能发布"的工作稿级结论；
  - `publish_gate.blocking_items` 是页面逐条阻断明细（含 `blocking` 阻断标记、`issue_kind`、`title`、`locator`、`actions`），与用户在本体发布弹框里看到的是同一份；
  - 清单过大时按字节预算保留前若干条并给出 `blocking_items_truncated` 说明，**不会静默丢清单**，完整清单用 `manage_ontology_release`（`op="check"`）读取；
- `publish_ready` 为 `null` 表示**本次没能读到发布检查**（原因在 `publish_check_unavailable_reason`，并会作为 `publish_check_unavailable` 告警出现）：此时**不允许**用本工具的 `passed` 回答发布问题，必须先调用发布检查入口核对；
- `validation_scope=application` 已把发布检查阻断并入 `application` 阶段门禁；其他范围只把 `publish_gate` 作为**信息**附上（不改变本范围建模结论），但结论文字会明确写出"阶段性口径 · 不是完整发布检查"。
