# 致知知识库接口

致知在 OntoPlato 域内提供文档接入、本体关联、证据检索和对象知识投影；本文列出实现边界及本地验收方法。

## 组件与存储

| 组件 | 位置 | 职责 |
| --- | --- | --- |
| 本体内核 | `packages/data-engine-core/.../episteme/` | 安装知识类、原生 Action、授权查询、文件读取和派生索引 |
| 协议适配 | `packages/workbench-server/src/services/episteme/` | 文件解析编排、Definition 范围、重排和能力目录 |
| 本地解析器 | `packages/workbench-server/resources/episteme/` | Poppler、Tesseract、LibreOffice 和 Office XML 解析 |
| 工作台 | `apps/workbench/web/src/episteme/` | 上传、检索、阅读、高亮、版本比较、审阅和术语维护 |
| 对象投影 | `packages/ontology-manager/resources/builtin-panels/object-detail/projections.json` | 可嵌入对象视图的相关知识；使用已注册的 `instanceKnowledge` 读取 |

安装在当前域增加 `episteme` 数据源路由和独立 PostgreSQL schema。业务数据源保留。原文件按字节保存，版本以 SHA-256 去重；更新已有文档必须显式提供 `document_id`。同名文件不自动覆盖。

## 接口

| 接口 | 用途 |
| --- | --- |
| `POST /api/episteme/install` | 由域管理员安装类、Action、工作流和应用入口授权 |
| `GET /api/episteme/spaces` | 读取授权知识空间 |
| `GET /api/episteme/documents?space_id=…` | 读取空间内文档 |
| `POST /api/episteme/upload` | multipart `files`、JSON `metadata` 和 `Idempotency-Key`；默认 HTTP 202 后台处理，`?wait=true` 同步等待；单次最多 10 文件、合计 64 MiB，单文件 48 MiB |
| `GET /api/episteme/ingestions?space_id=…` | 当前调用者在空间内可读文档的后台任务、阶段与结果 |
| `GET /api/episteme/object-types` | 当前调用者可读的业务类与字段 |
| `POST /api/episteme/object-options` | 在所选类内按名称、标识或账号搜索对象 |
| `POST /api/episteme/refresh-model` | 管理员同步中文模型及现有业务类关联，不增加角色授权 |
| `POST /api/episteme/search` | 关键词、向量或混合检索；默认只返回当前生效版本 |
| `GET /api/episteme/documents/:id` | 文档、版本、段落、提及和断言 |
| `GET /api/episteme/documents/:id/diff?from=…&to=…` | 指定两版当前解析修订的段落差异 |
| `GET /api/episteme/versions/:id/source` | 授权原文件；添加 `page` 获得 PDF、Office 或图片预览 |
| `POST /api/episteme/actions/:operation` | 按当前调用者权限执行知识 Action |
| `POST /api/episteme/object-knowledge` | 对象的挂载段落、文档声称和属性段落引用 |
| `POST /mcp/episteme` | Streamable HTTP MCP；每次按调用者权限生成能力清单 |

上传元数据包含 `space_id`、`title`、可选 `document_id`、`document_type`、`owner_id`、`labels`、`effective_from`、`effective_to`、`review_at` 和 `activate`。生效文档超过有效期或复审日期后进入待复审列表，责任人在文档库看到提醒，并可更新复审日期。时间采用 ISO 8601；`activate: false` 将已处理版本保留为草稿。新版本上传一次只接受一个文件。

入库注册经同一 `POST /action/execute` 的 JSON 请求形式执行，保留原有 Action 授权和幂等检查，避免文件 Base64 内容受 multipart 普通字段限制。Action JSON 使用独立的有界消息转换器容纳 Base64 膨胀，其他 JSON 与 multipart 接口保留原有限制；知识文件仍限定单个 48 MiB、单批合计 64 MiB。后端拒绝大小时保留 HTTP 413，不转换为通用 503。

检索接受 `query`、`space_id`、`mode`、`limit`、`object_ids`、`object_type`、`document_type`、`state`、`from`、`to`，以及可选 `definitionId`、`parameters`。`state` 支持 `active`、`draft`、`offline`；`from`、`to` 过滤版本创建时间。已发布 Definition 在服务端执行，空范围不会回退为全库。

后台入库以 HTTP 202 返回文档、版本和运行标识，上传完成即可关闭弹窗并继续工作。解析、抽取、索引和发布由 Praxis 持久化运行记录驱动，处理状态通过 `GET /api/episteme/ingestions?space_id=…` 查询；工作台内切换页面仍能收到完成或失败通知。后台调用使用加密保存的本次调用者委托，运行时重新执行既有 Action 授权，结束后清除委托；凭据过期或被撤销会失败，不会提升权限。调用方需要旧的同步返回语义时可显式使用 `POST /api/episteme/upload?wait=true`；MCP 入库保留同步语义。

`GET /api/episteme/object-types` 返回当前调用者可读的业务类型和字段，`POST /api/episteme/object-options` 按所选类型搜索名称、编号或账号。两个接口都经过本体查询的字段和行授权。对象知识使用中文类型下拉和可搜索对象选择器。管理员通过 `POST /api/episteme/refresh-model` 同步中文类、字段、内部关系和现有业务类型的提及引用；稳定标识和物理表保持兼容，业务对象不会被改写，也不会增加角色授权。

## 模型与授权

入库通过四步 Praxis 工作流提交段落、抽取提及与断言、建立索引、发布版本。L0 候选来自可读对象标识、名称和术语；歧义候选进入审阅。L1 只使用本体中存在且调用者可访问的属性、关系与对象。模型结果是文档声称，不修改业务对象字段。

模型抽取发生在已获准的 Action 内，输入、输出及运行编号保存在 `episteme_extraction`。写入使用 Action 准入、对象授权和幂等事务；发布使用文档修订号并要求索引完成。原文件下载要求调用者能读取文件全部段落。

关键词索引使用 CJK 字符和双字词，向量索引使用当前域配置的真实 embedding 模型。混合检索通过 RRF 融合并调用域内聊天模型重排；返回前重新验证当前版本、生命周期、过滤条件和授权。

`EPISTEME_EXTERNAL_LABELS` 是允许外部输出的标签集合，默认 `public`；空标签允许输出，未知标签拒绝。`EPISTEME_MODEL_LOCAL=true` 仅用于管理员确认模型确实在本地执行的部署，不影响 MCP 外部输出检查。空间标签向文档、段落、提及和断言传播；收紧父标签不会保留旧输出权限。

MCP 能力包括 `search_knowledge`、`get_passage`、`get_document`、`get_object_knowledge`、`resolve_term`、`ingest_document`、`submit_feedback`。资源模板是 `episteme://document/{id}` 和 `episteme://passage/{id}`。无相应能力的调用者看不到该工具。

## 解析与位置

支持 PDF、DOC/DOCX、PPT/PPTX、XLS/XLSX、Markdown、HTML、图片和纯文本。扫描 PDF 与图片使用 OCR。Office XML 保留块、幻灯片、工作表行和单元格位置；LibreOffice 预览结合文本匹配提供页面坐标。匹配不到的块保留结构路径，不伪造坐标。

文本跨度采用从零开始、结束不包含的 UTF-16 偏移，行号从 1 开始。PDF 坐标使用 point，OCR 坐标使用 150 DPI 渲染的 pixel；阅读器换算后高亮。Office 分页和 OCR 准确率受字体、版式及扫描质量影响，用户可以核对原文。

`EPISTEME_PYTHON`、`EPISTEME_OFFICE_COMMAND`、`EPISTEME_OCR_LANGUAGES` 可覆盖执行程序或语言；默认分别为 `python3`、`libreoffice`、`chi_sim+eng`。`EPISTEME_EMBEDDING_BATCH_SIZE` 控制向量请求批量，默认 8，范围 1–64，应不超过模型服务上限。生产镜像包含依赖。解析超时、缺依赖或空文字明确失败，不发布空版本。

## 工作台页面

应用显示名为“本体增强知识库”，位于业务菜单的“对象浏览器”之后；技术入口仍为 `/episteme`。

从左侧「致知」进入文档库、知识检索、术语表或对象知识。文档库支持名称、状态、类型和待复审筛选；「上传文档」打开包含文件、元数据、有效期和发布选项的表单。新版本必须选择已有文档作为入库目标。

点击文档名称进入阅读页，左侧显示原文或文本内容，右侧切换知识段落、待审内容和版本对比。点击段落定位来源；「编辑信息」修改元数据，「更多操作」提供上传新版本和下线。术语通过新建或点击已有行编辑；对象知识填写对象类型与标识后加载。导航、表单和生命周期标签随系统语言和主题显示。

页面保留 `/episteme` 入口；`view=search|terms|objects` 选择应用页面，`documentId` 和可选的 `passageId` 定位文档与证据。表单关闭或离开页面前会提示未保存的修改。

页头的**文档处理任务**在独立侧栏中展示，任务历史不再挤占阅读器或表格。对象知识、术语编辑、提及审阅共用类下拉和对象搜索；属性术语可选择该类的既有属性。弹窗和任务侧栏独立滚动，窄窗口下控件自动换行。

## 本地验收

使用隔离域和合成文档。下列脚本会在指定域创建验收空间，测试草稿、发布、版本、去重、差异、三种检索、到期与下线；凭据从环境读取，不写入文件或日志。

```bash
EPISTEME_BASE_URL=http://127.0.0.1:3000 EPISTEME_TOKEN="$ACCEPTANCE_TOKEN" node scripts/episteme-acceptance.mjs
pnpm --filter @ontomato/workbench-server exec vitest run src/services/episteme/__tests__ --minWorkers=1 --maxWorkers=2
```

需要安装 Poppler、LibreOffice、Tesseract 及对应语言数据后才能运行真实格式集成测试。候选和范围查询上限为 10,000 行，超限明确拒绝；本版本未验证大规模容量。问答、图邻域扩展、新对象创建、业务事实采纳和历史版本全文检索属于后续范围。
