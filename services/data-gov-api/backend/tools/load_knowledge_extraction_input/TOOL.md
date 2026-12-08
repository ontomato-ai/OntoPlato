# 读取知识提取上下文

读取知识提取任务的来源范围、Schema、文档分片、文件和附件依据。

当前会话关联知识提取任务时，工具自动恢复 `job_id` 和任务来源范围；项目、用户和会话字段由平台注入。

## 输出
- 返回数据源、知识来源、文档分片、文件和附件依据；受控数据样本由 `preview_data` 按需读取。
- 默认使用 `response_projection=compact`：`schema_inventory` 是本轮知识提取的数据源总览事实源。较小 Schema 返回完整字段依据；超过 20 张表或 400 个字段时返回 `schema_detail=summary`，保留完整表名、字段名、字段数、主键与外键线索，但不展开逐字段类型依据、注释和样本。大型总览用 `source_catalog` 描述来源，`tables[].source_ref` 引用来源，避免每张表重复来源信息。需要这些细节时，按 `detail_hint` 选择相关 `table_names` 调用 `fetch_schemas(detail=full, table_names=[...])` 分批精读；不要把大型 Schema 全量展开进模型上下文。`evidence.datasources` 只返回数据源身份摘要，不重复嵌套 `schemas`，知识来源 metadata 也只保留表名、行数、字段数和依据引用。`evidence.document_chunks` 只返回摘要与 `read_ref`，不内嵌原文；需要完整原文时按 `read_ref` 精确回读。
- 指定 `job_id` 时必须覆盖任务 `knowledge_source_ids` 关联的全部资料；`evidence_coverage` 给出来源和分块的总数、返回数及是否截断。若 `truncated=true`，应提高 `chunk_limit` 或通过 `read_knowledge(mode=evidence, source_ids=[...])` 分批回读，不得声称已完整读取。
- **依据锚点不需要你记分片号**：保存知识时给 `snippet`（分片里的原文逐字片段，12–120 字）与 `source_id` 即可，分片锚点由 `save_knowledge_candidates` 按引文确定性定位；`chunk_index`/`chunk_key` 只作可选提示。
- `evidence.document_chunks[]` 中的 `evidence_ref/read_ref` 是数据库依据引用，`is_file_path=false`；需要完整原文时，把 `read_ref` 放入 `read_knowledge(mode=evidence, source_chunk_refs=[...])`。
- 如果工具失败，根据错误信息调整参数或向用户说明缺少的业务前提。
