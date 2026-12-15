# 列出资料库文档

`list_project_documents` 列本项目资料库文件（只清单不读正文），不是工作区文件列表；未摄取的可再用 `inspect_uploaded_file` 读原文。

## 何时使用

- 用户说「我上传到资料库的文件」「资料库里有哪些文档」「按我上传的资料建模/提取」，而你需要先知道有哪些文件、`file_id` 是什么。
- 要判断某份资料**有没有被摄取**（`intake_state=ingested / not_ingested`）、有没有关联知识来源和分片。
- 拿到清单后：未摄取的文件直接 `inspect_uploaded_file(file_id=...)` 读原文；需要语义检索/证据引用再走知识来源。

## 语义边界（只做发现，不做读取）

- 本工具 = **列项目资料库有哪些文件**：只返回清单（`file_id`、文件名、类型、大小、模块、摄取状态），**不读正文**。
- 读**单个文件原文**用 `inspect_uploaded_file(file_id=...)`；未摄取的文件也能读，不要因为 `intake_state=not_ingested` 就说读不到。
- 读**已摄取的知识来源/分片**、做语义检索或取证据引用用 `read_knowledge`。
- 数据源与表结构用 `fetch_datasources` / `fetch_schemas`。
- 工作区文件列表（`ls`/`glob`/`read_file`）看到的是**运行时工作区**（`/uploads`、`/inputs/artifacts` 等），**不是资料库**；不能用它判断「用户有没有上传资料」，也不能因为它为空就断言「没有资料」。

## 参数

- `query`：可选，按文件名模糊匹配（不区分大小写）。
- `file_types`：可选，最多 20 个：类别（`document`/`spreadsheet`/`json`/`xml`/`parquet`/`sql`/`archive`）或扩展名（`docx`/`xlsx`/`pdf`/`md`/`csv` 等）。
- `limit`：可选，默认 50，上限 200。
- `include_intake_state`：可选，默认 `true`；`false` 时不回查摄取状态（少做查询，但看不到 `intake_state`/`knowledge_source_id`/`chunk_count`）。

## 输出

- 一行一个文件：`file_id`、`file_name`、`file_type`、`size_bytes`、`module`、`entity_type`、`intake_state`、`knowledge_source_id`、`chunk_count`、`created_at`。
- `intake_state`：本项目存在按 `file_id`/存储路径关联的知识来源 ⇒ `ingested`；否则 `not_ingested`。未摄取只表示还没登记知识来源，不等于内容读不到。
- `chunk_count`：只有能确定时给数字（文档分片表或知识来源元数据），拿不到就是 `null`，**不要当成 0**。
- `total` 是命中过滤条件的文件总数，`items` 是当前页（不超过 `limit`）；`hint` 给出下一步读取建议。

本工具只读：不登记、不摄取、不写任何业务状态。工作区里 AI 生成的产物（`workspace_output`/`workspace_script` 等）不属于资料库文件，不在这里返回。
