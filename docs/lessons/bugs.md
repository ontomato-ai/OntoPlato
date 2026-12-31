# 经验积累

## 2026-12-14 · 平台项目按需开通、同步读取按域归属

- 现象：平台用户打开工作台带 `projectId=2` 时 502「项目不存在或不可用」；数据同步页显示 0 条。
- 根因：治理项目只在人工建时存在；同步页读接口靠静态「域→项目」映射，换域即失效。
- 修复：`/api/v1/platform/session` 首次访问幂等创建项目（id=平台 projectId，`config.platform_domain_id` 记录归属）；
  桥接改调 `/api/v1/platform/projects?subject=域:用户`，只读该域所属项目；部署脚本 `ensure_sync_worker/bridge` 参数化。
- 防再犯：新环境先跑 `post_deploy.sh` 的 worker/bridge/自检三步；映射错误只会返回空列表，不会报错。

## 2026-12-22 · 格物原生会话与同步面板的生命周期边界

- 现象：原生建模对话显示“过程 N 步”却只有叙述、没有工具卡且多出空块；数据同步刷新或重新挂载时显示“已有数据同步面板打开，请先关闭后再切换。”
- 根因：原生 `conversationTurns` 只读 `AgentSession.history.messages`，忽略 `runs[].process` 里的工具/思考且保留空 assistant 输出；同步平台桥是模块单例，keyed 刷新时新旧实例的生命周期可重叠，旧清理还可能误清新桥。
- 修复：按 `process.order` 将 tool/thinking 与 assistant 文本一起投影到 ChatView 并跳过空 assistant；同步桥按实例身份保存为栈，最新挂载者生效，清理只移除自己的桥。
- 防再犯：原生格物聊天必须同时消费 `messages` 与 `runs[].process`；跨重挂载的模块级上下文不能只存一个可变单例，也不能把正常刷新重叠抛成业务错误。

## 2026-12-22 · 原生格物对话的思考显示与首次发送状态

- 现象：模型未开启 reasoning 时仍出现“已完成思考/正在思考”；首条消息发送初期出现“加载历史中…”与“执行中/本轮生成中…”并存、标题仍是“新会话”、已输入内容还留在禁用输入框。
- 根因：`runs[].process` 的 `thinking` 被原生投影无条件映射为 ChatView 的 reasoning；首次发送没有本地乐观用户轮，`session.set` 触发 `loading=true`，且标题/模型芯片只读服务端快照；原生无用量投影却保留了底部运行占位。
- 修复：原生投影不再暴露 `thinking`；新会话首个发送立即清空草稿、显示乐观用户消息/标题，该 id 的初始历史读取不置 loading；服务端回显后同 tick 替换；失败清乐观并恢复草稿；新会话 shell 未就绪时 composer 暂用入口 agent；原生隐藏无数据底部统计和重复上下文提示。
- 防再犯：原生聊天不要把 provider 的隐藏推理直接当产品状态；发送中状态要由本地 pending 与权威回显一致驱动，不能用服务端加载态覆盖乐观消息。

## 2026-12-22 · 平台域管理员与数据治理项目角色自动映射

- 现象：平台新建域的管理员（如 `test2`）打开格物后右侧提示“缺少权限：ontology.view”，发消息时又显示“当前项目尚未就绪。”。
- 根因：平台会话桥签发的断言只有 `platformAdmin:false`，没有携带平台域管理员事实；数据治理桥只认全局 `platformAdmin`，其余用户统一给 `system_viewer`（仅 `audit.view`），导致 `GET /api/v1/ontology/` 返回 403，模型上下文加载失败后 `projectId=0`。
- 修复：`governance-session.ts` 查 `sys_domain_membership.is_admin` 并在签名断言中增加 `domainAdmin`；`platform_bridge.py` 对 `domainAdmin` 仅为其域对应项目授予 `project_admin` 作用域（`scope_type=project`）；当平台撤销域管理员时只回收桥自动创建的授权（`granted_reason=platform_domain_admin`），不触碰手工授权。
- 防再犯：平台身份桥新增角色事实必须显式签名并按项目作用域映射；不要用全局管理员或普通 viewer 角色代替域管理员，也不能让客户端自行声明角色。

- 2026-12-22: 155 native GeWu chat files were session workspace attachments, not data sources. Template import also failed because compose env pointed DATA_GOV storage at /app/storage while API/worker share datagov_api_data at /app/uploads. Import structured chat attachments through uploadSourceFile and keep storage path/mount aligned.

## 2026-12-23 · 格物原生数据来源接入（AI 注册、目录刷新、空态入口）

- 现象：155 原生格物会话中用户要求新增 PostgreSQL 数据来源，AI 回答“没有数据来源注册能力”；手工新增确认后 toast 提示创建成功但右侧数据来源列表仍为空；空态“上传文件型数据来源 / 新增连接型数据来源”按钮无响应。
- 根因：原生会话技能 CLI 只暴露读取与 `writeOntology`，`gewu.saveDatasource` 虽已注册但 `prepareCall` 拒绝所有非 `writeOntology` 的 agentRun，模型因此没有可执行命令；原生 source browser 的 `refresh()` 用 `pending` 防重入，而 `handleModalCreate/Update`、`handleFileUpload`、`runSourceAction` 在 `pending=true` 内调用 `await refresh()` 所以直接返回；生成模板只绑定 `module-action`，漏绑 `tree-action` 与 `upload-file-datasource`。
- 修复：`ontoplato-gewu-modeling` 增加 `connection-test` 与 `datasource`（stdin JSON，只允许 name/type/description/tags/config）；允许 agentRun 的 `saveDatasource` 经平台确认与回读，密码字段声明为 secretFields；移除 refresh 的错误重入短路，补齐空态事件，并让 `serviceReadbackKey`/`sourceReadbackKey` 驱动数据来源目录自动刷新。
- 防再犯：新增原生写操作要同时打通 CLI、SKILL.md/references、operations.prepareCall allowlist、投影与测试；pending 状态不能作为刷新函数的全局互斥；原生转换模板监听的事件要与源 Vue 组件 emits 对齐。

## 2026-12-23 · 原生格物模型标签误显示为“读取模型中…”

- 现象：新建或切换格物会话时右下角反复出现“读取模型中…”，看起来像在读业务库或本体模型。
- 根因：原生桥注入的 ComposerModelChip 在两个 composerOptions 请求返回前把 config 置空；且 composerOptions 串行等待智能体表单与技能目录，它实际读取的是平台模型配置，不是业务数据。
- 修复：文案改为“读取模型配置…”；按 agentId 缓存上次成功结果、刷新不清空；composerOptions 增加 part=models|skills，分别加载模型与技能目录并各自更新。
- 防再犯：UI 状态命名必须写清读取对象；慢的辅助数据不能阻塞主状态展示；切换会话不要清空缓存后等待全量返回。

## 2026-12-23 · 信息环境官方 rc.43 只启动基础栈，原生格物报项目未就绪

- 现象：10.100.31.66 运行官方 `ontoplato-*:5.0.0-rc.43`（workbench 构建记录 `g2fae043e6f49`），页面出现 `DATA_SYNC_SESSION_UNCONFIGURED`、数据来源失败、项目未就绪；不是旧 iframe，rc.43 已是原生融合界面且已含域管理员桥修复。
- 根因：只启动了基础 6 容器，没有启动 `docker-compose.datagov.yml` 的 backend/worker/redis/sync；workbench 容器无 `DATAGOV_ASSERTION_SECRET`、`DATAGOV_API_URL`、`DATA_ENGINE_DATABASE_URL`，`governance-session.ts` 在请求时才抛 503。`/opt/ontoplato/deploy` 仍是旧部署文件，缺该 overlay。
- 修复原则：可选特性不能以“镜像里带 UI、部署里当必选后台缺失”的半启用状态交付；功能 UI 可见就必须有完整默认部署，否则整体关闭该功能并明确提示。
- 配置极简原则：可推导的不配（服务 DNS/URL、由既有 `POSTGRES_*` 拼出的 DB URL）；可生成的不手填（一次性生成并共享给所有相关服务的断言密钥，由 prepare-env 持久化）；必须显式的是拓扑选择、外部凭据、外部地址等不可推导项。
- 校验原则：health 必须覆盖“可见功能能否工作”的能力检查，不能只看进程存活；启动时 fail-fast，给出可操作错误（缺 DataGov 服务/请启用 overlay），不要等用户点功能才返回内部 error code。
- 防再犯：部署验收要同时核对镜像 revision、compose 全量服务与关键 env 是否存在、功能级读接口 smoke；禁止只凭 healthy 或“镜像已更新”宣称部署完成。

## 2026-12-24 · 格物会话：技能校验、附件白名单与导入回执

- 症状：GeWu 发送报 `SKILL_NOT_FOUND: Skill is not in this domain's catalogue`；页面操作列表报 `has no label for 'panels.dataSync.operations.publishSemantics'`。根因：系统智能体走普通技能校验，把 `selectionScope=system-only` 的平台内置技能拒掉；恢复发布绑定时用了不存在的 i18n key。
- 修复：系统智能体统一走 `prepareSystemAgentSkills`；操作标签复用已有 `panels.dataSync.publishSemantics`。防再犯：新增操作/内置技能要同时补回执与本地化测试，不要只在数据层验证。
- 症状：聊天传 CSV 被自动登记为数据来源并报 openpyxl 不支持 CSV；补丁后仍拒绝 zip/任意文件。根因：`modeling-session.mjs` 的 `addFiles` 有扩展名白名单，`stage` 还调用 `host.importAttachment → uploadSourceFile`。
- 修复：移除自动 importAttachment 绑定；聊天附件只 `host.upload`/`stageFile` 交 AI 工作区，允许任意合法文件名（仍限非空、≤50MB、每轮 12 个）。防再犯：附件输入不能用模板导入器；AI 自己写代码解析后统一用 `import-tables`。
- 症状：AI 已生成 import manifest 且外层显示“执行成功”，但来源清单没有新来源。根因：AI 的 `column_metadata` 多带 `data_type`，旧导入器只接受 `display_name`/`description`；后端返回 `success:false` 但 Workbench 方法未抛错，外层 intent 仍记为成功。
- 修复：后端 sanitize `column_metadata`（忽略类型提示，类型以 Parquet/CSV 为准）；Workbench 方法对未成功回执抛出逐表错误，CLI 读取失败原因。防再犯：批量写接口必须检查业务回执，不可用 HTTP 200/外层 `kind=success` 代替实际成功；导入后先回读来源清单。
- 交互说明：GeWu 默认“执行前确认”是会话级安全模式（右上角可切自动执行），不是提示词让 AI 多问。旧失败会话的历史回执不会自动更正，需用户取消当前确认并重新发起 import-tables。
- 症状：正确新建 PostgreSQL 来源 `123` 后来源树仍显示 0 张表；另一条 `crm` 连接测试无响应。根因：前端原生页面未挂载可选进度弹框，保存后不会轮询 `structure-recognition-status`，只在 8 秒后拉一次（识别被可选值域画像拖到 12.4 秒）；`crm` 是 AI 先传 `postgres` 被拒后误存成 `mysql` 连 5432，60 秒超时。
- 修复：系统智能体连接测试/保存统一规范化 `postgres/pgsql→postgresql`、`mssql→sqlserver`；结构识别先写 `completed` 再跑 best-effort 画像；画像采样从每表最多 30 次主键 seek 改为一次 `first_n LIMIT 200`（PostgreSQL 并发 4）；原生数据源创建在真正执行的 `manual-canvas/ManualCanvasPage.vue`（以及常规工作台 actions）主动轮询状态，`completed/failed` 后调用 `load({keepView:true})` / `loadWorkbenchResources()` 自动刷新来源树。不要只改 `workbenchDatasourceActions.js` 就假设原生 GeWu 已生效。
- 验证：目标机 PostgreSQL 源 id6 已落库 28 张表（287 列）；区分“接口返回200/来源为空”与“数据未落库”，用 `data_sources.status`、`structure_recognition_progress`、`table_schemas` 三处回执核对。

## 2026-12-24 · 数据同步：语义发布 SDK 调用与权限代号错配

- 症状：点击“发布到 OntoPlato”报 `Operation 'publishNativeSemantics' is not a single-object member write`。根因：该操作声明为无目标写操作，但组件用 `useMemberOperation` 调用；该 SDK 只接受 target 来自 input 的单对象成员写。
- 修复：无目标操作必须用 `usePanelContext().instance.writeOperation(instance.operationIdOf(member.key, name), {call:{target:null,input}})`；`core/member` 需导出 `usePanelContext` 供原生组件使用。生成后的 SDK/域组件要实际搜索调用形态，不能只测源码。
- 症状：非超管的管理员在数据同步页只看到“请联系项目管理员绑定此平台目标”，开始数据发布按钮禁用，后端自动绑定也可能拒绝。根因：真实权限种子/快照是 `release.target.manage`、`release.batch.view`、`release.batch.run`，同步代码却查不存在的 `data_sync.manage`/`data_sync.view`/`data_sync.execute`；`require_permission` 查不到权限定义还会 403。
- 修复：在 authz 常量集中映射 `data_sync.manage→release.target.manage`、`data_sync.view→release.batch.view`、`data_sync.execute→release.batch.run`；`require_permission`/`require_any_permission`/`AuthorizationService.has_permission` 统一规范化；`SnapshotService` 只对已授予的 canonical 权限回填旧别名。Workbench `platformTargets` 同时接受两套名称。
- 验证：用真实非超管 project_admin 调用 `SnapshotService.build_for_user` 与 `AuthorizationService.has_permission(...,"data_sync.manage")`；不能只看管理员超管或静态截图。避免“同时维护两套权限名”，新代码优先用已种子化 canonical release.*。

## 2026-12-28 · 格物原生上传误吞普通 CSV/TSV 首行

- 症状：新格物数据来源页通过原生文件选择器上传单行表头的 CSV/TSV 后，行数少 1，表名是随机哈希；第一行业务编号（如 `PAY-3001`）被当成显示名。根因：自动表头识别仅把长编号或纯数字当数据，短编号行数据占比低于阈值，被误判为两行表头中的显示名行。
- 修复：`services/data_access_schema_refresh.py::_looks_like_data_value` 识别 `^[A-Za-z][A-Za-z0-9]*[-_]\d{3,}$`，并补单行表头回归测试。必须同时重建/重启 API 和执行接入任务的独立 `datagov-worker`，仅重建 API 仍会丢行。
- 验证：隔离浏览器重传原 CSV/TSV，行数由 3/2 恢复为 4/3；未配中文名/类型行时表名哈希与 TSV 全 varchar 的限制仍存在。
- 格物原生画布：可见旧工具栏的 `＋ 新建对象/关系/业务域/从表创建` 仍走旧 API，而 `manualOperations.createClass` 是 unavailable，点击只报通用“新建对象失败”。应在宿主 `provide('gewu.manual.native.v1')` 并重定向旧可见入口到原生编辑器和原生确认，不要给旧直写接口补无确认 shim；空项目手动建模先通过原生 `ensureWorkspace` 创建空草稿。
- 模型配置跨部署迁移：`agent_runtime.model_settings.settings.connections.*.apiKey` 是按部署 `ONTOMATO_MODEL_RUNTIME_TOKEN` AES-GCM 封存的 `enc:v1:` 密文，直接复制会 500 `Decipheriv.final`。必须用源部署令牌解封并以目标部署令牌重新封存，仅写入隔离域；复制后应通过真实 UI 显示默认模型和实际会话返回双重验证。
- 格物数据发布 `自动` 模式无增量基线会回退全量；预检必须看“关系定义/对象”分项和提醒。对象实例可以 100% 成功而关系定义仍为 0（例如 `realization=deferred` 或基数未声明，日志显示“关系…本次不写入实例”），验收不能只看“同步成功”和对象行数，还要查目标库 `_datagov_ontology_relations` 与关系查询视图。
- TSV 不能只核对行数：本次目标库 `shipment.shipment_id` 实际保存整条带制表符的原始记录，其他列与外键全空，但浏览器同步回执仍报100%成功。应对每列逐值和外键连接计数断言，检查上传临时文件后缀/解析器选择是否把 TSV 当 CSV；`csv` 类型标签与真实分隔符对齐是疑点。
- TSV 物化根因与修复：快照读取用 `csv.Sniffer` 得到6列，但物化 worker 的 `SmartCSVConnector` 默认 pandas 逗号读取，`_file_connector_config` 未传 Tab；已按存储路径 `.tsv/.tab` 注入 `delimiter="\\t"` 并加单测，重启 API 与 worker 后重传副本，`datasource_rows` 逐行验证6个独立字段。注意同一文件旧来源及其发布/目标数据不会自动修复，需重映射并重新发布同步。
- 修复后同内容重传会被目录 `duplicate_of_datasource_id` 隐藏，建模清单不可见；需改变字节（如仅换行符）产生独立哈希并确认 `catalog_visibility=visible`。旧对象来源引用可能只能追加，不能直接覆盖，必要时新建替代对象/关系并明确标记旧对象废弃；发布检查“同步成功100%”前仍须逐表逐列、逐关系校验实际目标数据。
