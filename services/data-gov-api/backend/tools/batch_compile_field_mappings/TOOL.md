# 编译已有字段映射（不创建对象/属性）

**写属性后勿再调**（属性写入已同事务自动生成映射）；只在映射阶段补剩余字段；**必须给 `strategy`**。

**本轮意图校验**：工具会检查用户本轮是否要求映射/同步/发布或已进入映射阶段；只要求本体建模时返回
`mapping_stage_not_requested` 并跳过（不写映射），继续完成对象/属性/关系即可，不要重复调用。

## 何时不要调用

- `write_ontology(action=attributes)` 已经为单来源直连属性**同事务自动生成映射并编译本批规则** —— 每写一批属性就重复调本工具扫同一批字段属于无效动作；
- 只在**进入映射阶段**（属性已定稿、要给剩余未映射源字段补确定性映射）或补齐属性后**重新评估历史 unresolved** 时使用。

## 必须先给策略

`strategy` 必填，三选一，缺策略直接报错：

- `exact_name`：AI 明确授权"本次范围内按同名匹配"；
- `explicit_bindings`：必须给 `target_bindings`（source → class_name/attribute_name）；
- `dispositions_only`：只写 AI 指定的 `ignored_fields` / `unresolved_fields`。

**映射阶段专用，不是本体建模入口**：只把已存在的源字段编译到已存在的本体属性；不创建对象、不创建属性，不能用来补源字段覆盖率。

AI 给策略/目标，工具只执行物理映射判定与写入。消费预物化的 Schema/值域依据与当前本体属性，批量生成 direct/type_cast/date_format 候选映射，经 save_ontology_field_mappings 同契约写入。语义难点、复合编码、跨表 join 键留给第 2 层 Harness 处理。

## 必须先给策略

`strategy` 必填，三选一：

- `exact_name`：AI 明确授权“本次范围内按同名匹配”；工具只做机械归一化匹配，不替 AI 决定对象边界；
- `explicit_bindings`：AI 给 `target_bindings`（source → class_name/attribute_name），工具只做类型转换判定；
- `dispositions_only`：AI 只给 `ignored_fields` / `unresolved_fields`，工具不生成映射，也不自动找目标。

**一表多对象**：一张源表被拆成多个对象时，`table_class_bindings` 的 value 可传 class_name 数组；工具按每个字段的同名属性选择命中对象。已存在映射或逐字段 `target_bindings` 优先。

`save_compiled=true` 且写入 ignored/unresolved 时，结果会带 `post_save_coverage`：`post_save_unhandled_field_count`、`requested_fields_still_unhandled`、`attribute_without_source_count`。若请求的字段一个都没从 unhandled 中消失，会带 `no_progress=true`；此时不要重复同一批，按返回的真实字段逐条处理；属性无来源是另一类问题，不能靠源字段 unresolved 解决。

没有策略、或 `explicit_bindings` 没有绑定，工具直接报错；**绝不会自行把未匹配字段写成 unresolved**。

## 使用边界

- 先读取当前本体与数据源 Schema 确认范围；工具只消费已持久化快照，不现场爬样本。
- 范围：可选 datasource_id / table_names 收缩；**单次写入上限 2000 条字段处置事实（映射+忽略+未解决）**；大库按业务域拆成多次 `table_names`。
- 判定规则全部复用字段类型依据契约：同类型直连、int→bigint/double 直连、数值文本 type_cast、日期/时间文本 date_format（含规范 ISO 形态）、受控布尔文本 type_cast。**文本承载字段（文件源 `varchar`）直连到非文本目标一律不允许**。
- **无同名属性进 semantic_review，不写库**；只有“AI 已绑定属性、但类型/样本依据不足”才进 unresolved；目标属性 enabled=false 进 ignored_candidates；表未绑定本体对象进 object_binding_missing。`semantic_review` 不是处置事实，不会批量写成 unresolved。
- `save_compiled` 缺省 true；false 只编译不写入。
- `reprocess_unresolved` 缺省 false：历史 unresolved 默认按已处置跳过，所以覆盖统计会显示 `already_handled` 而不是缺口；**补齐属性后要重新评估历史 unresolved，必须显式传 true**。工具仍不会自动建属性，未匹配字段只进 semantic_review。
- 范围校验由平台按**当前**建模范围自动完成，不需要传 `scope_hash`（传了也只作记录）；范围变化不会阻止写入，越界来源引用仍会被逐条拒绝。
- AI 显式给的 `ignored_fields` / `unresolved_fields` 原样按契约写入；工具不自行生成。
- 返回编译覆盖统计与 semantic_review/unresolved 清单；后续第 2 层只处理这些剩余项。

## 字段处置状态对照（四工具共用权威口径）

本工具的四个分诊桶经 `save_ontology_field_mappings` 归一化为持久化 `status`，再映射到本体核心完成校验里的源字段覆盖口径：

| 编译分诊桶 | 持久化 status | 覆盖终态 disposition | valid 影响 |
|---|---|---|---|
| `mappings`（确定性候选） | `NULL` | `mapped` | 计入 modeled/handled |
| `ignored_candidates`（目标 enabled=false） | `ignored` | `ignored`（含 hidden 子集） | 计入 modeled/handled |
| `unresolved`（依据不足） | `unresolved` | `unresolved`（handled 但非 modeled） | 计入 handled，不计 modeled |
| `semantic_review`(no_attribute_match) | 不自动写，交第 2 层判断 | mapped/ignored/unresolved 之一 | 视第 2 层结果 |
| `object_binding_missing` | 不自动写，交第 2 层判断 | mapped/ignored/unresolved 之一 | 视第 2 层结果 |

- 同一源字段同一时刻只有一种终态：重新编译产生 `mappings` 后，同源字段旧的 unresolved 行会被 supersede 自动失效，不要重复跑编译来“验证”旧 unresolved 是否还在。
- 覆盖输出里的 `stale_resolved_field_count` 是历史僵尸行，下次任何写入都会自动清理，无需 Agent 手工逐个 ignore。
