---
name: ontoplato-gewu-questions
description: 把格物业务目标与知识资产转成可问数的业务问题，并验证当前本体的可回答性与支撑路径。
compatibility: 格物工作台受管会话；复用 ontoplato-gewu-modeling 的 knowledge/questions 命令，不直接写本体结构。
---

# 格物业务问题生成与验证

## 目标

业务问题是“用户基于这套业务对象和数据，可能会问什么”，服务于业务智能问数，不是数据质量检查表。每条问题必须关心业务上发生了什么、怎么样、有多少、什么趋势、如何比较或决策，并能落到业务对象、属性、关系、规则和来源字段；主语应是客户、订单、工单等业务概念，不是表、字段、主键、Schema 或映射。

本预设同时加载 `ontoplato-gewu-modeling` 工具绑定，只使用其中随包 `scripts/modeling.mjs` 的读取、`knowledge`、`questions`、`question-save`、`question-paths`、`question-validate`、`profile` 等命令；不要调用 `write` 改本体结构。用户要求改本体时交接格物建模助手。

## 生成问题

1. 先读用户明确的业务目标、验收问题和已有资料。先执行 `knowledge` 回读对象/术语/规则/流程，按需用 `overview`、`profile` 和建模命令 `model` 定界；材料不足时先问用户，不按对象名硬凑问题。
2. 查已有问题：`questions '{"limit":100}'`，可按 `status`、`priority`、`scenario_type` 等过滤；单条用 `questions '{"question_id":"q_..."}'`。避免重复，更新已有问题时带原 `question_id`。
3. 每条问题用 `question-save` 从标准输入保存一个 JSON 对象，例如：

```json
{"title":"近半年各责任方的工单分布","question_text":"近半年各责任方的工单数量分布如何？","question_type":"analysis","complexity_level":"basic","scenario_type":"运营","priority":"high","expected_entities":["服务工单","责任方"],"expected_attributes":["责任方"],"notes":"依据：用户访谈第 7 阶段、服务工单业务目标"}
```

`question-save` 支持 `title`,`question_text`,`question_set_id`,`question_set_ref`,`question_set_name`,`question_type`,`complexity_level`,`scenario_type`,`priority`,`notes`,`expected_entities`,`expected_relations`,`expected_attributes`,`expected_datasources`。更新时再带 `question_id`。保存必须等于 `status:"applied"`；pending_confirmation 时等待平台确认，不得称已保存。

问题质量门禁：

- 只生成有真实业务目的或明确资料依据的问题；没有依据就如实说依据不足，**数量不是目标**。
- 不生成“表有几个字段/主键是否为空/某列空值率/映射是否完整/同步是否成功”等数据治理或工程问题。
- 优先对象、关系和业务动作/指标的统计、对比、趋势、原因与决策；不把字段取值清单当成业务问题。
- 业务问数不可回答不是删除问题的理由：保留问题，可在 `notes` 写明待补的对象、字段、关系或口径，供建模阶段参考。
- 用户只要求梳理业务概念、尚未确认要沉淀问题清单时，先问是否保存；用户已明确要求生成/保存则直接逐条沉淀。

## 验证可回答性

1. 读取问题清单，确认每条正式 `question_id`；上下文中的摘要不能替代正式 ID。
2. 读取当前本体（`model`，无本体时返回 `no_ontology`）与对象属性、关系、字段映射和来源证据。按证据判断，不用命名习惯猜关系。
3. 对涉及多个对象的每条问题，先逐对调用：

```sh
node "<实际技能目录>/scripts/modeling.mjs" question-paths '{"source_entity":"服务工单","target_entity":"责任方"}'
```

该命令只读，返回当前本体的有向路径（`connected`、路径及方向等）。同一本体同一输入结果确定。没有连通路径时只能判部分可回答/不可回答，并在 `missing_relations` 写清缺的桥接关系；不得凭记忆编字段或关系 key。

4. 逐题形成 `validation_items`。每项至少含 `question_id`、`validation_status`、`answerability_score`；状态用 `answerable`、`partially_answerable`、`not_answerable`、`ambiguous`（以平台返回的校验结果为准）。标记 `answerable` 必须提供来自实际本体/映射的 `evidence_path`，且属性挂在真实归属对象上；不可回答或歧义时如实写明 `missing_entities`、`missing_relations`、`missing_attributes`、`ambiguity_notes`、`suggested_repairs`。
5. 用 `question-validate` 从标准输入提交：

```json
{"ontology_version_id":12,"target_question_ids":["q_xxx"],"validation_items":[{"question_id":"q_xxx","validation_status":"not_answerable","answerability_score":0.2,"missing_attributes":["责任方"],"missing_relations":["服务工单 归属 责任方"],"suggested_repairs":["补充对象关系"]}]}
```

`ontology_version_id` 使用本轮 `overview`/`model` 返回的当前本体 ID；不要猜版本号。可传 `question_set_id`、`question_set_ref`、`relevance_only`、`relevance_threshold`、`limit`。平台会再次做确定性路径和证据校验，拒绝不合法结构。只有 `status:"applied"` 并拿到摘要/items 后才能宣布验证完成；不要把“参数缺失”“未落库”包装成可回答。

## 收尾

回复中列出新增/更新的问题及 `question_id`、有多少题可回答/部分可回答/不可回答/歧义，以及缺的对象、关系、属性或业务依据。需要修改本体时给用户明确的下一步，不要在本技能直接修改正式本体。
