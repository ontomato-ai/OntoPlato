# 生成映射规则画布

保存 Harness Agent 已设计好的结构化映射规则画布，形成同步模块可读取的规则产物。本工具不调用大模型、不推理字段语义，也不是 ETL 执行器。

## 调用条件

- 先通过 `inspect_mapping_context` 获得当前项目、本体和真实 `mapping_definition_id`，并基于 Schema、样本与知识依据完成规则设计。
- 单条规则提交 `mapping_definition_id`、`nodes`、`edges`；批量复杂规则使用 `items`，每批最多 20 项。
- 可确定性编译的规则（simple 类型，以及结构化参数已落盘的复杂类型与 llm_structuring）优先调用 `batch_compile_mapping_rules`；只有结构化参数缺失或用户要求自定义复杂逻辑时才由本工具设计画布。
- 自动编译返回 `direct_mapping_type_mismatch`（例如 date→varchar）、复合身份标识，或 `missing_structured_params` 时，不要重复自动编译；用本工具显式写 `type_cast`/`date_format`/`identity + type_cast(string)` 等节点。
- `nodes`、`edges`、`items` 必须是 JSON 数组，不能序列化成字符串；节点键和连线端点必须真实对应。
- `generation_scope` 只能取 Schema 中声明的范围。允许的节点类型以 `node_subtype` 枚举为准，不要伪造未开放节点。

当前可保存的节点类型以 Schema 枚举为准；暂未开放的节点不得通过自定义名称绕过。

`transform/json_extract` 使用 `params.path`（根对象 `$` 或 `$.nested.business_key`）及布尔 `as_json`；对象/数组输出到文本属性时用 `as_json:true`，保留 JSON 数值与字符串的区别。不要用 `type_cast(json_text)` 或正则冒充 JSON 路径。`type_cast.target_type` 仅支持 string/integer/decimal/boolean/date/datetime/time 及对应 SQL 别名，未知目标在空输入时也会拒绝。

`transform/classify` 可接在取值、显式类型转换或计算后，按类型化条件给当前值分级。`params.value_type` 为 `integer`、`decimal`、`string` 或 `boolean`。`cases` 中每项提供 `result` 和一个条件：精确 `equals`，或数值 `min` / `max` 区间。区间至少有一端，默认包含下界、排除上界，可分别通过布尔 `include_min` / `include_max` 修改。条件不得重叠。`on_null` 默认 `null`，`on_unmatched` 默认 `fail`，两者均可选 `null`、`fail` 或 `default`。选 `default` 时提供同类标量缺省值。`"08"` 和 `"8"` 是不同的字符串，数字文本须显式转换后才能匹配数值区间。

`transform/date_diff` 只用作 `compound` 的首个转换，`params.fields` 依次绑定同一来源表的开始和结束字段。显式指定 `unit`（seconds/minutes/hours/days）、`timezone`（无偏移值使用的 IANA 时区）、`on_null` 和 `on_invalid`（null/fail）。输出是结束减开始的带符号经过时间，`days` 固定为 24 小时。可接 `classify` 并指定 `value_type=decimal`。

在线 `transform/lookup_map` 用平铺 `params:{datasource_id,table,match_field,return_field}`，按真实来源表读取；内联业务字典用 `params.mapping:{源值:返回值}`。缺失匹配默认空值，需其他值时显式 `default`。历史合法的嵌套 `lookup` 来源描述会在编译时规范为平铺 IR；来源描述不能直接作为业务字典执行。

提交 `direct` 或 `identity` 规则前，必须确认对应字段映射的源字段类型依据与目标属性类型兼容，**且存储值就是目标类型的原生表示**。`identity` 允许一种确定性表示桥接：依据确认源值是稳定整数身份、目标身份属性是字符串且只需无损字符串化时，保留 `identity` 语义并在画布中使用 `type_cast(string)` 节点；不能把它当成需要回到本体阶段改写字段映射类型的问题。文件型数据源没有数据库式字段声明，连接器生成的 `varchar` 只能表示文本承载：**文本承载字段直连到非文本目标一律不允许**（直连是原值透传、不解析，样本外一个空串或占位符就会写失败），规范 ISO 日期/时间文本用 `date_format`，受控布尔文本（`是/否`、`true/false`、`0/1`）用 `type_cast`，非规范日期格式同样用 `date_format`。数值文本、千分位、百分号或目标数值类型变化时使用 `type_cast`；占位符空值使用 `null_normalize`。`clean`、`regex_extract`、`concat` 不能单独冒充类型转换。源字段类型依据为 `insufficient` 时不要保存可执行规则；为 `conflict` 时禁止 `direct`/`identity`，只有画布真实包含能够解决冲突的明确转换节点且样例试跑覆盖异常值后才可保存可执行规则，未处理的转换失败按告警定位该映射和依赖它的最小执行单元。可安全执行的其他单元仍可继续。

`transform/llm_structuring` 只用于依据支持的非结构化文本抽取。其 `params` 必须使用 Schema 中的唯一结构：输入引用、对象形式 `output_contract`、抽取/自动化/验证策略；`output_contract.fields` 必须且只能声明当前映射定义对应的一个目标属性。一个源文本需要抽取多个属性时分别保存多条规则，同一记录会由同步端合并为一次模型调用。数组契约、嵌套 profile、字符串策略和原文兜底不受支持。

`transform/enum_map` 的 `params.mappings` 是「源值 → 目标值」映射表。业务名称示例为 `{"A":"有效","I":"停用"}`。按已确认目标契约输出标准码时，设置 `params.output_kind="code"`，例如 `{"mappings":{"05":"D"},"output_kind":"code"}`。省略该参数沿用历史校验。属性仍存原码、仅需登记含义时，使用本体属性的 `constraint_spec.enum_dictionary`，这项配置不执行转换。枚举转换未命中时使用显式 `params.default`，省略它时保留原值。当前 `enum_map` 不支持 `unmapped_strategy`，不要在规则或答复中承诺该参数。

`extraction_policy.max_output_tokens` 至少为 128；文本结构化结果必须完整返回规范 JSON 和依据，不能用过小预算让响应在 JSON 中途截断。

规则意图、依据、风险和样例试跑建议写入 `summary` / `rule_design_report`；确定性执行参数写入节点 `source_ref`、`target_ref` 或 `params`，不能只放在自然语言报告里。不得提交 `validation_summary`，真实验证结果只能由 `apply_mapping_operations(op=dry_run)` 运行后写入。显式保存即生成 `ready` 规则并同步编译可执行映射规则，不使用业务草稿状态。
