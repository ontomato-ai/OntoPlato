# 本体增强知识库接口

本体增强知识库在 OntoPlato 域内提供文档接入、本体关联、证据检索和对象知识投影；本文列出实现边界及本地验收方法。

本体增强知识库是默认内置应用。系统启动时为尚未安装的数据域自动安装知识模型、Action、工作流和默认空知识空间，并赋予已有域管理员角色入口与操作权限；没有全数据读取权限的管理员会获得仅覆盖知识库类的读取策略。运行中创建的新数据域同样自动初始化，无需在页面手动安装。已安装数据域继续执行资源对账，保留已有空间、文档和角色授权，不会在重启时恢复管理员主动删除的策略。普通成员仍需按角色授权；部署不会自动导入演示文档。

参见[知识库权限与场景范围](../capabilities/knowledge-access.md)，了解权限继承与 Agent 文档范围。

## 组件与存储

| 组件 | 位置 | 职责 |
| --- | --- | --- |
| 本体内核 | `packages/data-engine-core/.../episteme/` | 安装知识类、原生 Action、授权查询、文件读取和派生索引 |
| 协议适配 | `packages/workbench-server/src/services/episteme/` | 文件解析编排、Definition 范围、重排和能力目录 |
| 本地解析器 | `packages/workbench-server/resources/episteme/` | Poppler、Tesseract、LibreOffice 和 Office XML 解析 |
| 工作台 | `apps/workbench/web/src/episteme/` | 上传、检索、阅读、高亮、版本比较、审阅和术语维护 |
| 对象投影 | `packages/builtin-panels/ontology/object-detail/projections.json` | 可嵌入对象视图的相关知识；使用已注册的 `instanceKnowledge` 读取 |

安装在当前域的平台 PostgreSQL 中建立独立 schema，并由知识库独立托管自身对象类的存储路由，不改写域的业务数据源配置，也不向业务配置写入平台数据库凭据。原文件按字节保存，版本以 SHA-256 去重；更新已有文档必须显式提供 `document_id`。同名文件不自动覆盖。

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
| `POST /api/episteme/object-backlinks` | 按对象返回当前有效版本的已确认提及；有审阅权限时另含候选提及，附原句、上下文和版本 |
| `POST /api/episteme/document-links` | 返回指定文档版本中已确认提及的可读对象及原文依据 |
| `POST /mcp/episteme` | Streamable HTTP MCP；每次按调用者权限生成能力清单 |

上传元数据包含 `space_id`、`title`、可选 `document_id`、`document_type`、`owner_id`、`labels`、`effective_from`、`effective_to`、`review_at` 和 `activate`。生效文档超过有效期或复审日期后显示到期提醒，分别标明「有效期已过」或「复审日期已到」及对应日期。责任人可在文档库筛选到期文档，点击「处理提醒」检查并更新日期；不再使用的文档可下线。「待审内容」确认的是对象提及和文档声称，不会自动延长有效期或变更复审日期。时间采用 ISO 8601；`activate: false` 将已处理版本保留为草稿。新版本上传一次只接受一个文件。责任人显示成员姓名（无姓名时显示账号）；上传与编辑信息时可按姓名或账号搜索本域成员，保存的 `owner_id` 仍为成员标识。成员名称暂时不可用时保留原责任人，不用数字标识代替姓名。

在左侧「当前知识库」旁点击「新建知识库」，输入名称后自动切换到新库；各库的文档、检索、术语和文档图谱按空间标识分别读取。新建空间不自动创建私有或部门权限，访问范围仍由平台权限策略控制。

上传面板的「切片设置」可设置切片长度（200–16000 个 UTF-16 字符，默认 1600）与重叠长度（0–2000，默认 0，且必须小于切片长度）。API 对应上传元数据 `chunking: {"maxLength":1600,"overlap":0}`，参数随不可变版本保存在 `chunking_json`；使用不同参数重新上传同一文件会生成新版本。解析优先保留段落、标题与来源位置，长文本按配置拆分并保留准确的来源偏移，表格与图片不按字符切碎。设置只影响本次上传，不重新处理已有版本。

阅读器的「文档关系」支持手动添加同一知识库内的「引用」「补充」「替代」「相关」关系，支持说明与移除。方向按来源文档指向目标文档记录；移除将关系归档。「替代」仅表达联系，不自动下线旧文档。文档图谱同时显示手动关系与共同对象关联，选中连线可查看类型、方向和说明。写入通过 `save-document-relation` Action，必须有来源文档操作权限，且两个文档与所属空间均可读；关系读取也重新验证两端文档权限。手动关系存储于 `episteme_document_relation`，不作为已确认的原文声称。

入库注册经同一 `POST /action/execute` 的 JSON 请求形式执行，保留原有 Action 授权和幂等检查，避免文件 Base64 内容受 multipart 普通字段限制。Action JSON 使用独立的有界消息转换器容纳 Base64 膨胀，其他 JSON 与 multipart 接口保留原有限制；知识文件仍限定单个 48 MiB、单批合计 64 MiB。后端拒绝大小时保留 HTTP 413，不转换为通用 503。

检索接受 `query`、`space_id`、`mode`、`limit`、`object_ids`、`object_type`、`document_type`、`state`、`from`、`to`，以及可选 `definitionId`、`parameters`。`state` 支持 `active`、`draft`、`offline`；`from`、`to` 过滤版本创建时间。已发布 Definition 在服务端执行，空范围不会回退为全库。

后台入库以 HTTP 202 返回文档、版本和运行标识，上传完成即可关闭弹窗并继续工作。解析、索引、发布和本体增强由 Praxis 持久化运行记录驱动，处理状态通过 `GET /api/episteme/ingestions?space_id=…` 查询；工作台内切换页面仍能收到完成或失败通知。后台调用使用加密保存的本次调用者委托，运行时重新执行既有 Action 授权，结束后清除委托；凭据过期或被撤销会失败，不会提升权限。调用方需要旧的同步返回语义时可显式使用 `POST /api/episteme/upload?wait=true`；MCP 入库保留同步语义。

`GET /api/episteme/object-types` 返回当前调用者可读的业务类型和字段，`POST /api/episteme/object-options` 按所选类型搜索名称、编号或账号。两个接口都经过本体查询的字段和行授权。对象知识使用中文类型下拉和可搜索对象选择器。管理员通过 `POST /api/episteme/refresh-model` 同步中文类、字段、内部关系和现有业务类型的提及引用；稳定标识和物理表保持兼容，业务对象不会被改写，也不会增加角色授权。

## 模型与授权

入库通过 Praxis 提交段落、建立索引、按设置发布版本，之后抽取提及和声称。增强失败单独记为待重试，已建立的基础索引仍可使用。文档限制模型处理时只建立关键词索引，并继续遵守读取与出境授权。L0 候选来自可读对象标识、名称和术语；歧义候选进入审阅。L1 只使用本体中存在且调用者可访问的属性、关系与对象。模型结果是文档声称，不修改业务对象字段。

模型抽取发生在已获准的 Action 内，输入、输出及运行编号保存在 `episteme_extraction`。写入使用 Action 准入、对象授权和幂等事务；发布使用文档修订号并要求索引完成。原文件下载要求调用者能读取文件全部段落。

关键词索引使用 CJK 字符和双字词，向量索引使用当前域配置的真实 embedding 模型。问答默认使用混合检索，按 RRF 融合候选，可配置重排和相关性阈值。遇到向量服务不可用或当前模型待重建，问答回退到关键词。分段上下文和搜索结果仍经过版本、过滤条件和权限校验。

`EPISTEME_EXTERNAL_LABELS` 是允许外部输出的标签集合，默认 `public`；空标签允许输出，未知标签拒绝。`EPISTEME_MODEL_LOCAL=true` 仅用于管理员确认模型确实在本地执行的部署，不影响 MCP 外部输出检查。空间标签向文档、段落、提及和断言传播；收紧父标签不会保留旧输出权限。

MCP 能力包括 `search_knowledge`、`get_passage`、`get_document`、`get_object_knowledge`、`resolve_term`、`ask_knowledge`、`ingest_document`、`submit_feedback`。资源模板是 `episteme://document/{id}` 和 `episteme://passage/{id}`。无相应能力的调用者看不到该工具。

## 解析与位置

支持 PDF、DOC/DOCX、PPT/PPTX、XLS/XLSX、Markdown、HTML、图片和纯文本。扫描 PDF 与图片使用 OCR。Office XML 保留块、幻灯片、工作表行和单元格位置；LibreOffice 预览结合文本匹配提供页面坐标。匹配不到的块保留结构路径，不伪造坐标。

文本跨度采用从零开始、结束不包含的 UTF-16 偏移，行号从 1 开始。PDF 坐标使用 point，OCR 坐标使用 150 DPI 渲染的 pixel；阅读器换算后高亮。Office 分页和 OCR 准确率受字体、版式及扫描质量影响，用户可以核对原文。

`EPISTEME_PYTHON`、`EPISTEME_OFFICE_COMMAND`、`EPISTEME_OCR_LANGUAGES` 可覆盖执行程序或语言；默认分别为 `python3`、`libreoffice`、`chi_sim+eng`。`EPISTEME_EMBEDDING_BATCH_SIZE` 控制向量请求批量，默认 8，范围 1–64，应不超过模型服务上限。生产镜像包含依赖。解析超时、缺依赖或空文字明确失败，不发布空版本。

## 工作台页面

应用显示名为“本体增强知识库”，位于业务菜单的“对象浏览器”之后；技术入口仍为 `/episteme`。

从左侧「本体增强知识库」进入文档库、知识检索、术语表或对象知识。文档库支持名称、状态、类型和待复审筛选；「上传文档」打开包含文件、元数据、有效期和发布选项的表单。新版本必须选择已有文档作为入库目标。**预览切片**显示页覆盖、低置信 OCR、可疑乱码和重复文本等提示，展示前 100 个片段。可排除噪声或填写用于检索的校正文本，系统保留原句和坐标。**重新分段**可用已保存原文和新配置创建版本。**索引状态**显示当前向量模型的覆盖情况，具有索引重建权限的用户可发起重建。评测可以选择检索参数，比对 Recall@K、nDCG 和引用命中，并记录预期无答案的用例。

点击文档名称进入阅读页，左侧显示原文或文本内容，右侧切换知识段落、待审内容和版本对比。点击段落定位来源；「编辑信息」修改元数据，「更多操作」提供上传新版本和下线。术语通过新建或点击已有行编辑；对象知识填写对象类型与标识后加载。导航、表单和生命周期标签随系统语言和主题显示。

页面保留 `/episteme` 入口；`view=search|terms|objects|governance` 选择应用页面，`documentId` 和可选的 `passageId` 定位文档与证据。表单关闭或离开页面前会提示未保存的修改。

页头的**文档处理任务**在独立侧栏中展示，任务历史不再挤占阅读器或表格。对象知识、术语编辑、提及审阅共用类下拉和对象搜索；属性术语可选择该类的既有属性。弹窗和任务侧栏独立滚动，窄窗口下控件自动换行。

### 反向链接与文档关系

对象知识页的「反向链接」按当前对象的类型和标识读取当前有效版本的原文。普通读者看到「已确认提及」；拥有 `review` Action 权限的审阅者另见「候选提及」，可通过「核对挂载」核对原句、修改目标对象或驳回。两类提及分开计数，文档和段落均按当前读者权限筛选。结果按来源文档分组，可折叠、按文档名称排序、按类型和原文筛选；每页显示 10 个文档分组。证据卡片统一显示版本、生效状态及位置，可单独或统一展开上下文，并高亮本次提及的准确位置。

确认或纠正挂载只影响这次提及，不自动把原词加入术语表，也不采纳文档声称为业务事实。「加入别名」是独立操作，需要 `save-term` Action 权限并在术语表单中保存；已有术语不会因本次行为调整而删除。选择同名对象时应核对类型、标识和可见属性。

阅读器的「文档关系」以当前阅读版本为起点，默认仅展示已确认提及的对象；选择一个对象后，展开同一空间中共同提到它的其他当前有效文档。选择文档可并列核对来源文档和相关文档的原文依据，再打开相应版本。对象连线表示「提及」，手动文档关系单独显示；两者都不表示已核实的业务事实。关系视图使用完整阅读区，可在关系图和列表间切换，并保留当前选择。对象支持按名称、类型和标识搜索，相关文档支持类型计数和原文筛选；每列每页显示 8 项，可翻页访问全部可读结果。悬停或聚焦对象会高亮连接；连线支持鼠标及键盘操作，点击相关文档的连线可定位到关联依据。窄屏下节点纵向排列，证据分栏自动堆叠。筛选或切换版本后，不再展示已离开当前结果的文档证据。

交互参考 Obsidian 官方的 [Backlinks](https://help.obsidian.md/plugins/backlinks)、[Graph view](https://help.obsidian.md/plugins/graph) 和 [Page preview](https://help.obsidian.md/plugins/page-preview)，同时保留致知的权限、版本与事实边界。

`object-backlinks` 请求包含 `space_id`、`class_name`、`object_id`；`document-links` 请求包含 `document_id` 和可选 `version_id`。响应中的 `quoteStart` 和 `quoteEnd` 是原段落字符串中的 UTF-16 起止偏移（结束位置不包含在内），用于准确高亮重复出现的词。历史引用保留 `versionId`，即使对应段落已不可读，也不会改为展示当前版本作为该引用的依据。候选面板仅列出现有抽取产生的待确认提及，不扫描或创建新的提及。笔记编辑、个人空间、专题画板和 Markdown 库导出尚未提供。

## P1：问答、结构化证据与知识治理

结构化表格保留在段落的 `kind=table`、`structure_json` 中，包括列标题、数据行和原始行位置。每条非空数据行同时形成 `kind=table_row` 证据。Office、HTML、Markdown 与列位置对齐的 PDF 表格可在阅读器中查看；复杂合并单元格、无稳定列位置的 PDF 仍需核对原文。

图片和扫描页保留原图媒体引用。域内聊天模型接收有界图片输入后生成视觉描述，描述与 OCR 分开记录。通过 `GET /api/episteme/images/:passageId` 读取原图时重新检查段落、文档及版本权限。无法调用视觉模型或来源标签禁止出境时，保留原图和 OCR，`description_state` 明确记录 `unavailable` 或 `restricted`；不会把 OCR 称为视觉描述。可用 `EPISTEME_VISION_MODEL` 指定域内视觉模型，否则使用默认聊天模型。

`POST /api/episteme/search` 接受 `version_scope`（`current`、`history`、`all`）与可选的 `version_ids`。默认只读取当前版本；历史结果包含版本号和历史标识。开启 `neighborhood` 时必须指定一类对象和一个对象标识，仅扩展管理员在 `EPISTEME_NEIGHBOR_RELATIONSHIPS` 逗号列表中允许、且调用者可见的一跳关系，最多纳入 30 个邻居。各邻居按类与标识配对，不混淆不同类的同名标识。

`POST /api/episteme/answer` 接受 `space_id`、`query`、`route=auto|narrative|fact|mixed`、版本范围与可选对象。文档问题检索原文；业务统计和属性问题经现有取数员走 ABC 与 MQL；混合问题拆成两路。每句返回引用，证据不足返回 `insufficient`，混合问题只找到一路时返回 `partial`。事实结果保留取数员的正式数据集引用，以可读列展示，不把业务数据再次送入文档综合模型。工作台以右侧抽屉阅读问答、检索结果及对象知识的出处，关闭后保留当前页面。检索筛选可以选择已发布的 Definition 并填写声明的参数。

问答正文以紧凑段落展示，句末编号引用可直接打开对应版本的依据；同一来源重复引用时编号一致，完整来源列表默认折叠。回答的来源类型按实际引用区分文档、业务事实或两者混合。底栏可复制正文与编号来源、标记有帮助或提交纠错；纠错需选择原因，可补充说明，选择其他问题时必须填写说明。提交成功后显示反馈状态，失败保留输入以便重试；反馈进入知识治理审阅，不直接修改原文或业务数据。

SDK 的 `createKnowledgeClient` 使用调用方已有的认证 JSON transport，可入库、问答、检索、取段落、取文档、读取对象知识、解析术语、读取体检与提交反馈。REST 的 `POST /api/episteme/capabilities/:name` 与 MCP 从同一授权能力面编译。`inspect_knowledge_health` 供知识治理智能体读取所选空间的体检与指标；外部报告排除禁止出境的来源和工作台问答快照。MCP 的 `ask_knowledge` 返回文档答案和引用；业务事实问答当前在工作台执行，运行中的智能体继续使用自己的 `agent_channel` 调用取数员，不借用其他身份。

新版本发布时，未变段落延续沿革、提及与已确认声称；改变的证据标记待复核，删除或下线的证据标记失效。派生问答、条目和未应用提案在来源变化后标记过期。已采纳业务事实保留，证据状态独立跟踪；另一条当前证据仍支持同一事实时，体检不会误报为完全无证据。

知识治理页包括体检、反馈、知识缺口、问答记录、条目、评测与按类的对象知识覆盖率。覆盖率分母来自当前调用者授权的对象计数，文档关联率仍以有效文档为分母。确认的文档问答可回填检索，返回前复核来源是否仍有效。事实问答记录只对原取数人可见。评测保存预期与实际引用、命中、延迟、模型选择和解析器修订。条目支持对象综述或专题、逐句引用和人工修订；自动生成不会覆盖人工修改。对象知识页展示当前综述、实时业务属性和一跳关系。重新生成创建独立条目，保留原人工修订。评测支持逐题执行及整组回归。

### 可选扩展

两个扩展默认关闭：`EPISTEME_FACT_ADOPTION=true` 启用实例提案与采纳台，`EPISTEME_MODEL_COAUTHORING=true` 启用模式提案。管理员安装或刷新定义，再通过现有权限策略授权。扩展关闭时基础知识库仍可独立使用。

实例提案可指定来源文档和已有对象类型。表格编号列可直接形成行证据提案，文本候选要求编号和精确原文引句。人工核对相近对象并确认身份后，进入独立 Praxis 审批。创建要求完整的身份可见范围，不能把不可读的对象当作不存在。

采纳只接受当前证据支持的已确认声称。采纳台并列展示当前业务值、文档声称和出处；冲突不会覆盖业务值。服务端配置 `EPISTEME_ADOPTION_ACTIONS` JSON 数组，按域、类和谓词匹配已发布业务 Action。每项包括 `domain`、`class_name`、`predicate`、`action_id`、`key_parameter`、`value_parameter`、`labels`；创建实例使用 `predicate=__create__`。目标 Action 的冻结写入类必须匹配，目标分类必须覆盖来源标签，并用当前采纳人的凭据执行。需要审批的目标还须配置 `workflow_id`，待其 Praxis 审批完成后继续；目标步骤必须是 `execute`，拒绝后不执行该业务写入。`twoKeys` 在调用业务 Action 前检查两个不同审批人。来源下线只标记证据失效，不回滚业务事实。

模式提案至少引用两份独立文档，展示最相近的现有模式和不复用原因。确认后通过独立人工审批 Action 调用既有模型管理服务，并再次检查模型变更权限。新增类型使用本域已管理的 PostgreSQL 源；属性的存储创建限于该源管理的新类型，现有业务源须先由其拥有者准备字段。批准的新类型可从原证据生成实例提案，仍须身份审阅和业务 Action 采纳。

## P2 能力

管理员可通过 `EPISTEME_CONNECTORS` 配置 JSON 数组，每项为 `{"id":"shared","kind":"directory","root":"/path/to/documents"}` 或 `{"id":"website","kind":"web","url":"https://docs.example.com/page","filename":"page.html"}`。空间中创建来源后，由来源所有者手动同步；同步沿用文档入库与发布流程，保留来源文件对应的文档和版本，逐项报告失败。目录限制文件数量和大小，跳过符号链接；网页不跟随重定向。移除来源文件不会自动下线文档。协作文档支持 Confluence：配置 `{"id":"collaboration","kind":"confluence","url":"https://wiki.example.com/wiki","page_ids":["123"],"authorization_env":"EPISTEME_CONNECTOR_WIKI_AUTH"}`，对应环境变量保存完整 Authorization 值，仅服务端读取，不返回给浏览器。同步按来源串行执行；同页更新沿用文档身份。定时同步尚未提供。

知识治理提供空间、对象和 Definition 范围的订阅以及站内已读回执，读取时重新检查当前权限和 Definition 范围。模型快照可列出可能受 ontomap 变化影响的文档，并通过入库工作流发起重新抽取；执行者需要完整的当前段落和抽取记录访问权限。开启模式共建后，可以从多份文档提出空模型的初始类型、属性和关系，也可以提出有出处的 Definition、Metric View、Workflow 和 Skill 候选并人工审阅；确认后可导出带提案编号、审阅人和文档/版本/段落引用的 JSON 审阅稿；导出重新检查当前证据和读取权限，交由对应能力工作台编辑及发布。审阅稿不会自动创建或发布可执行能力。

P2 隔离域验收已实际覆盖：目录来源首次同步后保持文档身份并生成不可变新版本；内容未变时去重；暂停来源后拒绝同步。空间订阅会生成站内通知和已读回执。合成模式提案通过 Praxis 人工审批后进入受影响文档重抽取计划，重抽取完成后待办清空。重启对账还发现并修复了历史审批工作流缺少可执行步骤投影的问题。

空模型提案的依赖排序逻辑由服务端测试覆盖。端到端冷启动验收仍未通过：另一个已配置嵌入模型的 test 域中，合成文档可以发布，但冷启动批次请求被拒绝，模式提案请求返回 `KNOWLEDGE_MODEL_INVALID`；该部署还提供了 P2 界面，却没有连接器、通知和重抽取计划 API 路由。应在部署了当前 P2 服务端路由且模型能返回符合要求的提案结构后重验。P2 能力升格目前提供带证据的已审阅提案，由对应能力工作台继续编辑和发布。

## 本地验收

使用隔离域和合成文档。下列脚本会在指定域创建验收空间，测试草稿、发布、版本、去重、差异、三种检索、到期与下线；凭据从环境读取，不写入文件或日志。

```bash
EPISTEME_BASE_URL=http://127.0.0.1:3000 EPISTEME_TOKEN="$ACCEPTANCE_TOKEN" node scripts/episteme-acceptance.mjs
pnpm --filter @ontomato/workbench-server exec vitest run src/services/episteme/__tests__ --minWorkers=1 --maxWorkers=2
```

需要安装 Poppler、LibreOffice、Tesseract 及对应语言数据后才能运行真实格式集成测试。候选和范围查询上限为 10,000 行，超限明确拒绝；本版本未验证大规模容量。扩展验收应使用独立演示类型和受编号约束的测试 Action，避免改写已有业务对象。
