# 写入本体（建模写入口）

`action=field_mappings` 的普通文本结构化规则各自对应一个本体属性。`semantic_extraction_profile` 包含 `eligibility_reason`、`sample_evidence`、`rejected_alternatives` 和 `output_contract`；请结合样本说明为什么采用语义抽取。字段的 `value_schema` 可声明标量数组和对象数组的成员结构。跨表、跨对象复用时，可将冻结结果按稳定键分配给多个对象属性，成员行用作关系驱动表。联合抽取草稿存于 `action=modeling_draft` 的 `payload.payload.joint_preparation`（内层为草稿正文，`payload.draft_key` 取血缘回执的 `draft_key`，更新时填 `payload.expected_revision`），与画布共用同一份准备计划。

工作区变更可传 `action`、`change_file` 和预览返回的 `expected_file_sha256`。重映射另传 `expected_effect`。文件只装本批业务字段。成功回执的 `working_copy_status` 和 `source_stamp` 表示工作稿是否发生变化及其当前基线，后续发布和同步分别执行。若基线已变，刷新工作文件，核对本批差异后预览。

新建或修改对象、属性、关系。可基于合并中间表快照新建业务对象和属性，或给已有对象补映射；生成快照不等于已建对象。
写入本体对象、属性、业务域和关系，并可保存属性的允许值 `constraint_spec.enum`、存储值及编码含义 `constraint_spec.enum_dictionary`，以及独立的字段转换意图 `mapping_intent`。

局部重映射用 `apply_operations` 的 `payload.remapping`，按稳定键提交 `entities`、`attributes`、`relationships`、`field_mappings` 或 `remove_mapping_keys`。用 `preview_ontology_change_impact` 预览同一份改动，提交时把返回的 `effect` 填入 `payload.expected_effect`。新旧绑定在同一批切换。身份确认只应用工作稿，发布沿用现有发布检查。

**批量新建按业务域提交（一个业务域一批、10~20 表）：同批带 objects+attributes+domains+relationships。**

若保存返回 `platform_reserved_projection_name` 或 `sql_projection_name_collision`，读取 `validation.issues` 中的对象、技术键、实际投影名和 `suggested_key`。按 `parameter` 调整请求的本体技术键，保留原始来源表列及身份输入。未显式指定技术键时，服务选择可用名并在 `normalized_keys` 中返回实际采用的名称。

已有属性的按键取值使用 `action=apply_keyed_lookup`。将按键预览的同一组配置放在 `payload.keyed_lookup`，用预览返回的 `fingerprint` 填写 `expected_fingerprint`。确认后仅替换该属性的映射并编译。多值模式将关联行的非空返回值去重并稳定排序，无匹配时返回空列表。

删除本体关系：`apply_operations` → `delete_relationship`（按 `relationship_key`）；仅改语义或解除绑定用 `update_relationship`，不删关系。

**新建对象簇按业务域分批写（一个业务域一批、10~20 表）：同批带 objects+attributes+domains+relationships，禁止逐对象调用本工具。**

**新建对象簇用 `action=batch_write`**（批量、同批带 `object_decisions`）；`modeling_draft/save` 只用于画布线稿。

**属性可带 `mapping_intent` 传转换意图；建模阶段的对象/属性/关系/业务域在这里写；字段映射编译器不能替代本工具。** 在同一次 `batch_write` 里提交本轮有依据的对象、属性与必要关系。允许保存用户要求的部分模型。对象有来源但物理身份尚未查实，可先提交定义并省略 `identity_rule`。提供真实来源绑定或身份时仍校验引用。物理身份只决定依赖它的实例能否写入。现有对象仅修改语义时保留已确认的身份，禁止造表、造列或用本体技术键顶替实例身份。

本体写入的统一入口，用 `action` 走一条写入通道，替代分散的 upsert_*/apply_operations/modeling_draft/field_mappings/phase_artifact/commit_revision。

**批量对象簇/大规模优先走 `batch_write`：AI 先判断，工具只执行，不替 AI 选表/生成对象。**

属性写入可带 `mapping_intent`：在同一个 `write_ontology` 调用里声明转换意图（如 `{"mapping_type":"date_format","output_format":"YYYY-MM-DD"}`、`{"mapping_type":"enum_map","enum_mappings":{...}}`），工具会合并进自动生成的字段映射 `semantic_mapping`，再自动编译规则；不需要事后另开画布补。复杂复合身份拼接仍建议显式画布。

枚举属性的允许存储值写入 `constraint_spec.enum`。若还需要保存实际存储值的业务含义，可写 `constraint_spec.enum_dictionary`，例如 `{"completeness":"confirmed","items":[{"value":"08","label":"低压"}]}`。只掌握样本时使用 `observed`，不要把它申报为完整值域。`value_domain` 不是支持的顶层属性参数；实际转换仍用 `mapping_intent`。回读目标属性和规则版本，分别确认字典是否保存、转换是否编译和试跑。

属性约束记录业务用途和维护依据。来源、转换与对象身份由映射规则表达。已有明确的系统维护依据时，属性通用语义类型 `constraint_spec.semantic_type` 可表达系统记录 UUID（`system_record_uuid`）、内容修订号（`system_content_revision`）、软删除标志（`system_soft_delete_flag`）和写入来源（`system_write_origin`）。来源映射优先，发布编译生成各目标的取值计划。

`batch_write` 的参数就是 AI 已判断好的一批对象图：

```json
{"action":"batch_write","payload":{
  "objects":[
    {"class_name":"customer","name_zh":"客户","table_name":"md_customer","datasource_id":635,
     "domain_key":"master_data",
     "identity_rule":{"rule_type":"single_table","source_key_fields":["customer_code"]},
     "source_refs":[{"datasource_id":635,"table_name":"md_customer"}],
     "attributes":[{"name_en":"customer_code","name_zh":"客户编码","source_field_refs":{"datasource_id":635,"table_name":"md_customer","field_name":"customer_code"}}]},
    {"class_name":"sales_order","name_zh":"销售订单","table_name":"md_sales_order","datasource_id":635,
     "domain_key":"sales",
     "identity_rule":{"rule_type":"single_table","source_key_fields":["order_no"]},
     "source_refs":[{"datasource_id":635,"table_name":"md_sales_order"}],
     "attributes":[{"name_en":"order_no","name_zh":"订单号","source_field_refs":{"datasource_id":635,"table_name":"md_sales_order","field_name":"order_no"}}]}
  ],
  "domains":[{"domain_key":"master_data","name_zh":"主数据"},{"domain_key":"sales","name_zh":"销售"}],
  "relationships":[{"relationship_key":"customer_has_order","source_entity_key":"customer","target_entity_key":"sales_order","predicate_zh":"拥有","predicate_en":"has","cardinality":"one_to_many","boundary_decision":"keep_as_relationship","relationship_definition":{"version":"object-relationship/v1","realization":"deferred","match":{}}}],
  "object_decisions":[{"source_table":"md_customer","decision":"core_object","target_object":"customer","reason":"独立客户主数据"},{"source_table":"md_sales_order","decision":"event_or_fact_object","target_object":"sales_order","reason":"独立交易事实"}]
}}
```

- **一批 = 一个业务域**：本批涉及的 `domains`、对象、属性、关系一次传入；写完的返回里看 `coverage` 自检，再进下一个业务域。
- 对象带 `domain_key` 时，工具在写对象后直接归入该域；**本批 `domains` 必须包含这些域**（缺域时归域会被跳过并回 warning），不要先建一堆空域、所有对象留成未分域、最后再统一 assign。
- AI 新建关系先用已有业务依据读出“起点 → 主动谓词 → 终点”：人员负责工单，班组包含人员。收到 `ai_relationship_direction_review_required` 时核对两端、基数、匹配条件和绑定角色，勿只换标签、猜物理字段或修改存量以绕过提示。
- 关系可以放顶层 `payload.relationships`，也可以放对象内 `relationships`（省略 `source_entity_key` 时按所在对象补）；两种写法都会被写入，**不要因为“先写对象、关系下次再补”让关系漏落**。
- 工具**不会**根据扫描结果替你挑表、不会自动生成对象、不会自动补 `core_object` 决策；哪些表/字段可写、边界是什么，必须由 AI/用户判断后传入。
- 输出回计数、`coverage`（`batch` / `project_totals` / `source` / `warnings`）与错误。按本轮范围解读 `coverage.warnings`。仅交付对象或属性时，零关系、零分域可符合预期。可独立提交的对象簇无需等待其他范围补齐。
- 这是批量对象簇的主路径；不要再先草稿生成再 apply。
- 单次上限：20 个对象、500 个属性、50 条关系；超限返回 `batch_too_large`，AI 按对象簇/字段段拆多次调用，工具不静默截断。

`modeling_draft` 仅保留为兼容/预览入口；它不替 AI 挑表或生成对象。

- `entities` / `attributes` / `relationships` / `domains`：原子 upsert（各自参数与分项工具契约一致）。`entities` 的标准载荷：

  ```json
  {"action":"entities","payload":{
    "entities":[{"entity_key":"uom","class_name":"uom","name_zh":"计量单位","source_tables":[{"datasource_id":620,"table_name":"md_uom"}],"identity_rule":{"rule_type":"single_table","source_key_fields":["uom_code"]}}],
    "object_decisions":[{"source_table":"md_uom","decision":"core_object","target_object":"uom","reason":"独立主数据对象"}]
  }}
  ```

  也兼容画布词 `class_key/display_name/object_boundary_decisions`，以及 `name` 作为 `name_zh` 的别名；**不要**用 `apply_operations(upsert_class)` 代替实体写入。

  **批量写入纪律**：同一对象簇的对象、属性、关系应尽量在一次动作里提交（`entities` 最多 50、`attributes` 最多 200、`relationships` 最多 50）；`entities` 里可以同时带 `relationships`，身份规则变更和受影响关系必须同一批提交（工具现在会在同一事务里自动把依赖关系端点对齐到新身份，不需要你手工补关系端点表达式）。**不要一个对象调用一次 `write_ontology`**——那会显著拖慢建模，也更容易在中间批次被 scope/身份门禁打断。

  **属性写入的自动映射边界**：写属性时会为**单来源直连**属性自动生成字段映射，并只编译本批属性的映射规则；这不等同于映射阶段。**不要每写一批属性就调用 `batch_compile_field_mappings` 重扫同一批字段**；映射阶段对“还没有映射的剩余源字段”做一次覆盖编译即可。

  **对象级关系定义（新关系）**：
  - 独立提交 `relationship_definition`，例如 `{"version":"object-relationship/v1","realization":"materialize","match":{"kind":"attribute_match","conditions":[{"source_attribute":"owner_account","target_attribute":"account","operator":"eq"}]}}`。两端对象、谓词和业务基数照常校验；零来源、零映射、未定义实例身份时也能保存自洽定义。
  - `realization` 必须明确：`deferred` 后续决定/绑定；`materialize` 计划生成实例；`semantic_only` 明确不生成实例。三者不因缺映射自动互换；`semantic_only` 也允许保留业务 `match`。`match` 可省略或为 `{}`，不为保存定义而编造条件。
  - **数据源是否存在不是选择 `materialize` 的依据**：数据源已存在，用户也可以只先建本体或暂不接数据源；这时用 `semantic_only` / `deferred`。只有用户明确要生成关系数据、同步或连线实例时才用 `materialize`；意图不明确先 `ask`，不要从“有数据源”推断物化。
  - 条件只引用对应端点对象的稳定 `attr_key`，不用物理字段或可变显示名；显示名更改不改引用，技术键重命名/属性删除必须先处理被引用依赖。缺失对象/属性、跨项目或跨本体端点仍拒绝。
  - 实例连接使用对象映射转换后的值：单来源 `direct` 直接比较；已有有效映射 IR 的确定性投影（如 `type_cast`）通过 `join_projections` 比较；目标端是生成身份时，必须有已确认的来源关系事实。纯桥表通过独立 `relationship_mapping` 绑定；多值、歧义、无法证明的来源须明确报告待绑定或 `unsupported`，保留定义，不退回 raw 字段猜测。
  - **`materialize` 未就绪时不要改业务映射/身份规则，也不要要求重写全部关系**。工具返回的 `next_actions` 会给出：改为 `semantic_only` / `deferred`（只建本体，不需要来源事实），或确认来源关系依据（确实要生成关系数据）。按用户意图选择，不要绕过依据校验。
  - 定义保存成功不代表实例就绪：`deferred` 无执行规格，`materialize` 缺条件/映射/身份时 pending，`semantic_only` 为 not_required。新定义没有就绪编译计划时不得回退旧 `relationship_rule`，也不得把零关系当作生成成功。删除映射保留定义与关系，只使执行证据失效。
  - `relationship_definition={}` 是旧关系兼容状态；不得从旧物理连接反推对象定义，也不得改写已冻结执行计划。新定义的执行规则由平台编译，调用方无需填写 `materialization_mode` 或手写物理 join。

  **纯桥表与业务关联实体**：纯桥表不创建 OntologyEntity，两端保存 `cardinality="many_to_many"` 的业务关系；菱形节点只是视觉投影。业务关联记录确有业务属性或独立生命周期时，显式写 `entity_type="association_entity"` 保留真实对象；普通业务对象使用 `business_entity`。`entities`、`batch_write.objects` 与 modeling plan 都接受该字段，省略时已有对象保留分类、新增默认 `business_entity`；开放字符串兼容历史分类。纯技术桥表不是 entity 类型，只能用关系 `relationship_mapping.kind="junction"` 表达；不靠 AI 倾向、对象名或表名自动分类，不按表名自动删除既有对象。

  桥绑定独立保存为 `relationship_mapping={"version":"object-relationship-mapping/v1","kind":"junction","datasource_id":635,"table_name":"student_course","source_conditions":[{"relationship_field":"student_id","object_attribute":"id"}],"target_conditions":[{"relationship_field":"course_id","object_attribute":"id"}]}`，可带 `schema_name` / `table_ref`；两侧至少一条条件。物理表/字段只属于此绑定，业务定义仍为 `object-relationship/v1`，`match` 可为 `{}`。平台编译 association/source/target 角色和 SQL，调用方不手写物理连接。

  单写、`batch_write`、`apply_operations(update_relationship)` 和 modeling plan 均遵循：省略 `relationship_mapping` 保留，显式 `{}` 清空。`object_attribute` 引用对应端点稳定属性键，重命名/删除前须先修改条件。无来源新多对多关系也可独立保存并导出 ontomap，选择绑定仅影响实例执行就绪。

  **身份/legacy 来源关系表达式格式（仅旧执行契约）**：
  - `identity_rule.id_expression`：`{namespace}_Class:{physical_table.field}`，复合键用 `hash_v1({table.f1},{table.f2})`；
  - `relationship_rule.from_id_expression` / `to_id_expression`：**不需要你传**——它们是两端对象身份规则的派生值，工具会按对象当前唯一标识自动生成/纠正；你只要给对 `source_entity_key` / `target_entity_key` 和 `join_condition`。对象还没有唯一标识时，工具会明确提示你先给对象定标识，不要自创表达式；
  - `join_condition` 用物理表/列：`tableA.fk = tableB.pk`；
  - **嵌套关联键已有确定性提取能力**：原始 JSON 对象、数组或 JSON 文本可通过列级 `value_binding` 或 `relationship_rule.value_bindings={"tableA.fk":{"key_path":"[*].sid"}}` 指定取值路径（如 `$.a.b`、`items[0].id`、`[*].sid`），供 join 和 identity 使用；不必先把 JSON 转成属性映射结果。列级定义优先于同名规则级定义，写关系保留其他显式绑定。
  - **连接与属性映射独立**：关系读取原始源值并按取值契约提取，不依赖属性 regex 的运行顺序；不能将 LLM 任意生成/归一化的映射结果直接混入连接。需要其他转换时应有可回读、确定性且经验证的来源键。姓名/展示名不默认是稳定键，作为连接候选须给出当前业务范围内的唯一性、重名及稳定性证据，作为身份还须满足身份契约。
  - **路径多值不等于任意展开**：身份必须解析成单值，多值报歧义；关系只在执行契约支持的驱动侧按值展开并限制组合数，非驱动连接仍要求单值。不能用 `[0]` 静默截断本应多值的业务事实，也不能仅声明 `many_to_many` 就假设任意数组可物化。
  - 同一物理表的父子关系是两条来源记录：声明 `target_table` 为真实表、`target_table_alias` 为终点角色（如 `ASSET_PARENT`），连接条件使用该角色和物理列；`materialization_driver.datasource_id/table` 明确同一来源，或在 `table_sources` 显式绑定角色。工具派生端点时会保留角色。使用 `direct_fk`；`same_table_split` 仅用于同一来源行拆成两个对象，不能代表父子自关联。
  - 表名用物理 `table_name`（`table_<hash>` 或英文名），不要用中文 sheet 名，不要写裸 `table.field`（必须是 `{table.field}`）。

  **维度对象去重（2026-11-04 必读）**：客户、坐席、商品、仓库这类**被事实/明细表用外键引用的维对象**，在来源表（订单、会话、台账）里同一身份天然出现多行，这是正常形态，不是身份错误。
  - 身份用**自然键**（如 `{af_order_snapshot.customer_id}`），并显式声明 `identity_rule.row_policy="distinct_by_identity"`（等价写法：`identity_rule.strategy="distinct_values"`）；
  - **不要**为了满足“身份唯一”把行主键拼进身份（如 `hash_v1({t.customer_id},{t.id})`）——那会把一条维记录拆成多条对象；也不要用“多表合一”去凑唯一性；
  - 物化/数据同步阶段会按 `object_row_policy=distinct_by_identity` 按身份收敛为一行；
  - 只有**事实对象**（每行一个对象）才要求身份逐行唯一（`row_policy=per_row`，默认）。
  关系校验对维对象端点的重复身份只给 info 提示，不再阻断关系。

  **文档/业务概念对象（无物理表可定位）**：`identity_rule.rule_type` 写 `document_concept`（不要带 `primary_source_table`/`source_key_fields` 等物理来源键），或直接省略 `identity_rule`/`source_refs`；文档证据引用可带 `source_type=document/file/document_chunk/knowledge_source`，这类引用不参与数据源范围校验。**不要为了过门禁编造 `table_name`/`field_name`**——编造的来源表/字段会被“来源无法在当前项目建模范围中唯一定位”拒绝；若门禁返回该错误，按返回的 `details.empty_contract_paths` / `details.available_datasources` 修正，而不是换个表名重试。

- `apply_operations`：更新或删除**现有**本体结构。删除本体关系是本工具的 `op`，不是单独的工具名。先用 `get_ontology_state(scope="relationships")` 回读本项目的关系键和两端对象；同名谓词可能对应不同关系，不用显示名猜键。只有用户明确要删除这条关系且已确认对象和影响时才执行。例如（尖括号替换成回读值）：
  ```json
  {"action":"apply_operations","payload":{"operations":[{"op":"delete_relationship","relationship_key":"<已确认的关系键>"}]}}
  ```
  核对 `applied[].result.deleted` 和 `skipped`，再回读同一键；`deleted=0` 不是已删除。如果只是核验失败、想解除物理绑定或想保留为纯语义关系时，**不要**删除重建。只询问能否删除时只查契约；权限或门禁拒绝时如实报告具体原因，不要说平台没有工具。
- `batch_write`：AI 已判断好的一批对象图（对象+属性+关系）直接落库；**不替 AI 选表、不自动生成对象**。批量对象簇主路径。
- `modeling_draft`：兼容/预览入口（save/read/list/preview/apply/discard）；不替代 `batch_write`。
- `field_mappings`：**显式**字段映射保存（人工/语义确认的 enum、lookup、表达式、文本结构化等）。确定性 1:1/type_cast/date_format 不要逐条手写，交给映射阶段的批量编译器。
- `field_mappings` 的**删除**通道（2026-11-07）：传 `payload.remove_mapping_keys=[mapping_key, ...]` + `remove_reason`。
  - 只删**映射事实**，不动源字段、不动本体属性/关系；同事务让对应可执行规则版本失效并写审计，结果回带 `removed_count` / `missing_mapping_keys` / `retired_rule_versions`。
  - 删除后源字段回到「未处置」（会重新计入覆盖缺口）：如果这个源字段本来就不参与建模，**同批**用 `ignored_fields` 给它写处置，别用删除顶替忽略。
  - 回答里必须如实报告删除条数；`verification.verified=false` 或 `missing_mapping_keys` 非空时不得声称已完成。
- `field_mappings` 的**属性不用映射**通道：`payload.unresolved_fields` 里带 `target.class_name` + `target.attribute_name`（两个都要给）+ `reason`。
  - 它解决的是「这个本体属性不需要来源字段」（源系统未采集 / 由规则计算 / 不发布），发布检查不再把它算成「属性没有来源字段」。
  - **只给 `source` 不带 `target`** 的 unresolved 只解决源字段覆盖率，属性维度照样阻断（真机项目 64 的坑）。
  - 属性确实不该存在于本体时，才用 `apply_operations(delete_attribute)`；不要用「删除映射」或「忽略源字段」假装解决了属性问题。
- `phase_artifact`：阶段产物归档（evidence_analysis / quality_snapshot）。
- `commit_revision`：把当前本体工作稿固化为不可变修订。
- `question_validation`：写入业务问题可回答性验证结果（不是读校验；查询问题清单用 `list_business_questions`）。**这是唯一会写验证记录的入口** —— 业务问题列表状态、发布检查第 5 步、同步预检的 `questions_not_fully_validated` 都只读这里落库的记录：
  - 载荷：`payload.validation_items`（单批 ≤200），每项 `question_id`（公开 ID）+ `validation_status`（`answerable` / `partially_answerable` / `not_answerable` / `ambiguous`）+ `answerability_score`（0-100）；可选 `coverage_score` / `missing_entities` / `missing_relations` / `missing_attributes` / `ambiguity_notes` / `suggested_repairs`。
  - `answerable` 必须带 `evidence_path`（对象/属性/关系真实 key）：平台会做存在性、属性归属、连通性与方向校验，不通过整批拒写；给不出依据路径就只能标 `partially_answerable` / `not_answerable` / `ambiguous`。
  - 可选 `target_question_ids` / `question_set_id` 收窄本批范围（`validation_items` 不得越界）。
  - **建模报告里的 `question_support` 只是报告叙述，不产生验证记录**；只写报告不清门禁。

边界：
- 本工具是写入/提交层，调用会受到写授权门禁约束；不是流程执行器。
- 一次只做一个动作；不要用 `apply_operations` 代替本应原子提交的一批对象/属性写入。
- 写入后回读计数、对象身份的 `auto_validation` 和 `deterministic_completion`。`background_validation_relationship_keys` 列出提交后系统会校验的关系，可从本体状态回读校验结论。无需为同一批反复提交或主动触发校验。
- 成功写入可能附带 `performance_advice`（advisory）：系统根据剩余字段、write/execute/batch_write 次数判断当前逐表写入是否低效；若建议 `batch_write`，下一批按 5–8 表对象簇提交，不要逐表 execute 再逐表写。它不自动切换工具，也不改变校验。
- 正式发布不在本工具内，走发布链路。
