# 管理源字段

管理来源字段：托管数据源支持字段增删与类型修正；在线关系型/API来源可维护展示语义与关系/身份取值契约，不修改上游物理数据。

## 操作（用 `datasource_id` + `table_name` 定位；字段级 op 还需 `field_name`）
- `add_field`：追加字段（只加结构，默认不动已有行）。`data_type` 默认 `string`（支持 `string/int/bigint/double/decimal/boolean/date/timestamp`，接受 `integer/float/number/datetime` 别名）；`nullable` 默认 `true`；建**非空**字段必须同时给 `default_value`（平台回填已有行并把 `row_version`+1）；与已有字段重名会报错。
- `remove_field`：**破坏性且不可恢复**（删结构 + 抹掉已有行该列值 + 从已确认逻辑表列清单移除）。必须先用 `ask` 说明影响、取得明确同意后带 `user_confirmed=true` 重试；主键字段要先清除或调整主键；`affected_field_mapping_count` 要如实转述给用户。
- `correct_type`：按 `family`（identifier/numeric/date/timestamp/boolean/text）修正业务语义类型，用**全量已持久化行**确认后落库，不一致时返回推荐类型。仅文件型/staging。
- `set_comment` / `set_display_name` / `set_semantic_description`：改字段注释 / **中文名（界面短名）** / 业务说明。三者不可互换：`display_name` 是用户看到的中文短名；`comment` 是来源注释或解释；`semantic_description` 是口径级说明。表级对应的是 `table_comment`（表的中文业务名）。
- `set_value_binding`：配置关系连接和对象身份使用的取值路径（支持API、文件及关系型）。例如 `key_path="[*].sid"` 将 JSON 文本或对象数组投影成稳定关联键，`clear=true` 清除人工覆盖；原值不变，属性显示仍由独立映射规则决定。返回 `value_binding` 与 `requires_relationship_revalidation`，保存后须重新校验关系、创建新发布版本才影响后续同步。它不是引用 `regex_extract`/LLM 映射输出；先核对目标 `rowid/accountId/业务键`，不要把姓名当身份或把多值截取第一项。
- `set_primary_key`：设置表主键字段列表（空数组清除；**不需要 `field_name`**；一次调用只写一张表）。若该表在**已发布**候选里会返回 `published_release_impacts`+`warning`，必须告知用户并取得同意（平台不拦）。仅文件型/staging。

## 什么时候别用
- 要**删整张表**：用「管理源表」的 `remove_table`。
- 本工具只维护正式表结构。已有数据的换版需明确指定目标及替换范围，按文件源更新契约执行。
- 关系型数据源加列/删列不在平台侧发生（物理结构由源库决定），请在源库改完再刷新结构。

原子业务 Tool，不是流程执行器；多步计划由 Harness Agent 使用 DeepAgents 原生工作区/shell 能力完成。
