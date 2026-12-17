# 读取知识与原始依据

盘点项目知识资产（对象/术语/规则/关系/流程的清单与详情），也可追溯来源依据和语义搜索候选，不调用生成式模型。**`inventory` 同时回答"项目绑定了哪些行业素材包"**（`industry_materials`：平台已发布包数、本项目绑定数与包名）——盘点一次就能看清知识层与行业参考的现状，不必等用户提醒。

## 模式

- `inventory`：返回对象、关系、术语、规则和流程的紧凑定位清单；定义、属性、表达式、流程节点和风险详情不在清单中展开。`type_pages` 给出每类 `returned/total/truncated`，需要详情时按类型或 ID 读取 `detail`。同时返回 `industry_materials`（行业素材绑定事实 + `next_step_contract`：有相关素材时用提问能力问用户要不要引用，用户没表态就不引用）。
- `detail`：按类型或 ID 返回语义结构，以及紧凑的对象属性和字段绑定。对象通过 `attribute_columns=[name,label,type,sources,flags]` 说明 `attributes` 每行的含义，并返回与属性行顺序对齐的 `attribute_ids` 供后续精确编辑/删除；`flags` 只列出为真的 `identifier`、`required`。不展开来源元数据、依据引用或质量统计。
- `evidence`：按知识、`source_ids` 或 `source_chunk_refs` 返回依据引用，并回读项目原始资料片段。
- `search`：使用 `query` 从项目语义索引召回相近知识和 `document_chunk:<id>` 候选，供去重或定位原文。召回是**混合排序**（语义相近 + 字面关键词）：可用 `keywords` 补编号/专有名词这类字面线索（省略时平台自动拆词），用 `min_score` 与 `relative_floor` 立相关性门限，用 `required_knowledge_types` 声明本次需要的类型——**声明后只有每类都有命中才算依据充分**。每条命中都带 `hit_type`（结构化知识 / 原文分片）、`match_reason`（凭什么命中）、`chunk_meta`（原文分片的资料与序号）；返回体给出 `evidence_sufficient`、`score_gate` 与未覆盖的类型。
- `duplicates`：写知识前做同义/重复体检（对象/关系/术语/规则），返回疑似重复候选与下一步确认方式；不再单独调用重复检查工具。

`search` 还支持两种"把召回收紧"的手段（都可复核，返回体里能看到实际生效了什么）：

- **证据域限定**（`evidence_scope`）：把召回限定在某份资料 / 某个分片 / 某一章里，而不是全项目平铺——例如"只看这份访谈记录里怎么写的"用 `source_ids` 或 `chapter_titles`，"只看这个分片"用 `chunk_keys` / `chunk_indexes`。多个域之间是 AND。
- **词表扩词**（`expand_vocabulary`，默认开）：用项目本体与术语的**别名**补关键词（"售后" → "退换货"），提高同义表达的召回；扩展了哪些词会在 `vocabulary_expansions` 里列出，觉得噪音大可以关掉或自己给 `keywords`。

**相关性门限与命中来源**：每条命中的 `signal` 说明它凭什么被召回——`semantic`（向量确实贡献了相似度）、`keyword`（命中了问题里的词）、`none`（**只剩相关性/维度地板分，既没语义相近也没字面命中**）；`score_components` 给出向量/关键词分量的实际值，可复核。不传 `min_score` 时平台**默认丢弃 `signal=none` 的零信号命中**（这类条目只是"排在前面"，不代表相关）；要全量浏览（含零信号）显式传 `min_score=0`。找依据时建议再叠加 `relative_floor` 0.4–0.6（本机实测：相关问题 0.56–0.58；纯乱码问题没有语义/字面命中，只看 `signal` 就能识别）。

`search` 结果只是候选线索（返回体带 `candidate_only`）。需要核对结构时使用 `detail`；需要采纳事实或核对出处时使用 `evidence`。不能只凭向量命中生成知识、本体或映射；`evidence_sufficient=false` 只表示"这次没有可支撑的依据"，**不等于"项目里没有这个事实"**，不要据此下"不存在"的结论。

嵌入模型不可用时检索会**显式降级**为字面检索（`retrieval_mode=lexical` + `degraded_reason`），只按关键词命中召回；这时不要把结果当成"语义检索已经查过"，也不要因为降级就断定没有相关依据——要么补关键词重试，要么改用顺序回读原文。

传入带类型的 `knowledge_ids` 时，只返回这些 ID 对应的知识类型；不会同时展开其他类型的全部素材。结构检查应先用 `inventory` 定位，再用带类型的 ID 集合读取必要详情。

按 `source_ids` 读取整份长资料时，检查 `source_chunk_page.truncated`。若为 `true`，把 `source_chunk_page.next_offset` 作为下一次 `chunk_offset`，直到读取完成。

所有读取均按当前项目隔离。项目、用户和会话字段由平台注入。
