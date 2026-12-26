# 需求与架构决策

## 2026-12-14 · 平台项目按需开通、同步读取按域归属

- 现象：平台用户打开工作台带 `projectId=2` 时 502「项目不存在或不可用」；数据同步页显示 0 条。
- 根因：治理项目只在人工建时存在；同步页读接口靠静态「域→项目」映射，换域即失效。
- 修复：`/api/v1/platform/session` 首次访问幂等创建项目（id=平台 projectId，`config.platform_domain_id` 记录归属）；
  桥接改调 `/api/v1/platform/projects?subject=域:用户`，只读该域所属项目；部署脚本 `ensure_sync_worker/bridge` 参数化。
- 防再犯：新环境先跑 `post_deploy.sh` 的 worker/bridge/自检三步；映射错误只会返回空列表，不会报错。

## 2026-12-20 · 数据同步平台读法不要等外部指定（用户纠偏）

- 平台无法指定读法；OntoPlato 与格物是同一代码仓库、同一数据库，B 可以直接扩展 contracts read-owners / workbench-server handler / data-engine-core 与 DataAdapter，并可直接读取同一库的数据表；不再以「需平台属主指定读法/接口」为阻塞。
- 后续按 docs/design/2026-12-20-datasync-target-shape-plan.md 的 P1→P5 直接实施：先 platform:SyncBatch 等同步对象读法 + 具名操作 + 投影接线，再 DataAdapter 批量写与调度身份。

## 2026-12-20 · 155 的 workbench 运行镜像 ≠ origin 分支源码

- 155 上 A 的 workbench 容器跑的是 `workbench:deploy-amd64`（2e42bec 的 dirty 构建），含 A 未提交的
  `datagov-sync-read.ts` / `/api/datagov-sync` / `agentDefinitionGrantReadRegistrations`，且缺较新的 locale 文件；
  `/data/ontoplato-fusion` 只有 A 的旧提交 + 脏工作树改动。
- 给 B 做隔离 workbench 时，从同一镜像另起容器（13081、独立 env 副本、DATAGOV_API_URL 指向 B 的 data-gov-api），
  仅 `docker cp` 本次新增/改动的文件；**不要整目录覆盖 `/app/packages`**，也不要在 A 源码目录 git checkout。
- 该镜像的 `/api/datagov-session` 不回 `projectId`；workbench-server 内直接用 `DATAGOV_ASSERTION_SECRET`
  自签 `domainId:userId` 断言打治理后端 `/api/v1/platform/session`（不带 project_id 解析域项目、再带 project_id 登记成员），
  比依赖该路由的响应稳定（见 `packages/workbench-server/src/services/data-sync/panel-reads.ts`）。
- 155 旧 workbench 镜像还没有 `local-operations.ts`、`environment.workbenchInternalUrl`、新版 `server-operations` 注册名；
  给两边都能跑的同步操作/读法要少依赖新 helper（内联 inspectImpact/targetSchema、自己读 env），部署时对旧镜像做文本增量 patch（apply-p2.py）。
- 2026-12-20：同步投影改为绑定 `platform:SyncBatch` 等读法后，155 的 **前端 web 产物** 还是旧 contracts，浏览器会在
  `/api/product-panels/nested` 响应后做 `Read is not registered for the declared source` 校验并阻断面板。改平台读法+投影
  data 时必须重建/替换前端 web 产物（不只重建 workbench-server 源）；否则先把 DB 定义回退，别把 A 的页面留在报错状态。
- 新增 panel member 输入映射（`members.<slot>.inputs`）与投影 `inputs`/`operations` 同时引入时，PUT 有顺序依赖：
  projection 先只加 inputs/data（不要 operations）→ panel 加 state+inputs → projection 再加 operations；回退倒序。
- 2026-12-20（P3 实机通过）：只重建 workbench web（`apps/workbench` 的 `vite build --config web/vite.config.ts`）并替换 B 容器的
  `/app/dist/web` 就解决了 `Read is not registered for the declared source`；B 网关可用 A gateway 配置把 `$workbench/$web`
  换成 `gewu-b-workbench:3000`（13082）。验证完仍把共享 DB 的产品定义回退给 A 的旧前端，避免 A 页面报错。
- `useMemberOperation(name)` 在操作目标输入（如 `batchTarget`）刚 set 后描述符会短暂 loading，`run({})` 需等
  `state.value.status === 'ready'`；实机已确认平台影响确认弹框与 `/api/panel-operations/intents` + `/dispatch` 生效。
- 2026-12-20：给旧 workbench 镜像补新 read 参数（如 `syncRefresh`）不能整文件覆盖 `panel-projection.ts`（会用新分支
  imports 导致 `component-reference` 找不到）；从镜像取原文件后只 sed 插入 schema/case。治理后端错误体常在
  `detail.message`/`msg`，governanceErrorMessage 已兼容，否则只看到通用 "Data synchronization request failed"。
- 2026-12-20：给旧镜像补新平台类型（如 `platform:SyncModel`）时只改 `read-owners/data-sync.ts`（新文件）并在旧
  `platform-object-identifiers.ts` 末尾追加一个常量即可，`platform-object-types.ts` 的 `...dataSyncTypes` 已覆盖；
  不要覆盖旧镜像的 identifiers（A 的 dirty 版本有额外标识符）。模型 list 接口 data 是数组（不是 {items}）。
- 2026-12-20：给旧镜像新增操作 label 时，容器 locale 文件与仓库文件结构不同（en.ts 只 spread platform-ontology-en，
  无直接 key；不能按仓库文件列表循环复制 `en.ts`）；按容器 locale 文件在已有 `panels.dataSync.messages.recordDeleted`
  行后插入新 key 即可（apply-r16.py）。`dataSyncOperations` 数组自动通过已注册的 `...dataSyncOperations` spread 生效。
- 2026-12-20：155 旧 workbench 的 registered-read-plan 对读 handler 抛错返回 flat `{status:"error",message,code}`，
  新前端 SDK 要 `{status:"error",error:{...}}`，会触发 ZodError（path ["error"]）。在旧镜像验证新读法错误路径前，
  需给旧容器补 `presentationFailure`/refusal 归一化或读 handler 自己返回合法 shape。
- 2026-12-20：已给 B 容器旧 registered-read-plan 打 `refusal()`/ZodError 分支归一化补丁（patch-rrp.py），
  向导第 2 步能正确显示 preflight 真实错误（目标连接失败），不再 ZodError。该补丁仅运行时旧镜像需要，仓库新源码已归一化。
- 2026-12-20：TS 模块内的 `export const dataSyncOperations = [..., prepareSyncRebuildTargetOperation]` 若写在被引用 const 之前会 TDZ
  运行时报错；新增操作常量要放在数组声明之前（或数组移到最后）。
- 2026-12-20：P4 DataAdapter 已有底层 `insertObjects/updateObjects/deleteObjects/createEdge/deleteEdge/createClass/createEdgeType`；
  缺显式幂等 materialize/batchUpsert/关系边批量/批量删除契约。适配器经 `DataAdapterProvider`+`DataAdapterRegistry` 构造；
  sync-engine 仍直连目标库（main.py 多处 psycopg/pymysql），需要改走平台内部写 API。
- 2026-12-20：DataAdapter 新增 `batchUpsertObjects` 默认拒绝、PostgreAdapter 以 `INSERT ... ON CONFLICT (pk) DO UPDATE` 实现；
  本地 mvnw 编译 data-engine-core + postgresql 适配器通过（无 Java 单测执行）。
- 2026-12-20：继续新增 `batchDeleteObjects`（显式主键列表、空集合不删全部、PostgreSQL 生成按 pk 的 delete 列表）与
  `upsertRelations`（默认循环 createEdge；PostgreSQL junction 已 not exists 幂等）；mvnw 编译通过。仍缺 materialize 与平台写 API。
- 2026-12-20：PostgreSQL 沙箱 `createClass` 不创建 PRIMARY KEY/UNIQUE，`ON CONFLICT (pk)` 会失败；batchUpsert 已改为
  update-then-`insert ... where not exists` 幂等流程。materialize 仅新增默认拒绝契约，PostgreSQL 实现待补。
- 2026-12-20：PostgreAdapter.materializeSyncTarget 已实现（to_regclass 判断建表、JDBC 列元数据补缺失列、createEdgeType 幂等关系载体）；
  mvnw 编译通过，未跑真实库数据测试。列元数据按当前 catalog 物理名查；建表仍未加唯一约束（并发 upsert 保护待补）。
- 2026-12-20：data-engine 显式写入口加在 WriteFunctionOperationService/Controller：batchUpsert、batchDelete，沿用
  previewRefusal + checkClasses(QueryGrant write classes) + grant() sandboxId/domainId；mvnw 编译通过。仍非 sync-engine 专用身份 API。
- 2026-12-20：又补 `/writeFunctionOperation/upsertRelations`（checkClasses 取 edges 的 source/target 类）与
  `/writeFunctionOperation/materializeSyncTarget`（classNames/edgeTypes），mvnw 编译通过；sync-engine 仍未切换调用。
- 2026-12-20：sync-engine 真实 sink 在 `app/targets/m3/sink.py`、`targets/plugins/mysql/sink.py`、`targets/plugins/dm/sink.py`，
  由 `targets/registry.py` 插件注册表加载；`release_pipeline.py:CollectingTargetSink` 只是预览 no-op。切换平台写通道要针对这些 sink。
- 2026-12-20：新增 sync-engine `app/targets/platform_writer.py`（stdlib urllib + 可注入 sender）与 2 个单测（本地 pytest 通过）；
  调用 data-engine 4 个 writeFunctionOperation 显式写端点，但尚无人调用（sink 未接线）；
  端点目前仍用用户 grant 的 sandbox/domain，service 身份/目标绑定 token 待设计。
- 2026-12-20：pipeline_objects 有 object_id+values(jsonb)，pipeline_relations 有 from/to_class/id；SQL sink 的
  `_object_parts` 还会按目标表模型 bind_object_values/system_values 并排除关系 FK 列，platform sink 不能简单透传 values。
- 2026-12-20：新增未注册的 `targets/platform_sink.py`（TargetSink 形状，经 PlatformWriteClient 写平台端点），
  `tests/test_platform_sink.py` + writer 测试 3 passed；当前透传 values，目标列模型映射/注册/集成未做。
- 2026-12-20：data-engine 4 个显式写端点新增 service token 通道 `X-Data-Sync-Write-Token`==`DATA_ENGINE_SYNC_WRITE_TOKEN`
  （匹配时从 body 取 sandboxId/domainId 并跳过用户 grant/previewRefusal/checkClasses）；PlatformWriteClient 支持 service_token。
  mvnw 编译 + pytest 3 passed。共享 token 非按目标绑定身份，审计/目标归属校验待补。
- 2026-12-20：P5 起点：workbench-server `services/scheduling/` 主要是触发器读法/客户端与 schedule-applications 路由；
  同步计划触发适配器/执行身份/审计尚未设计实现。
- 2026-12-20：新增 `targets/plugins/platform/plugin.json` 与 build_platform_sink/test_platform_connection（target_type=platform），
  registry 测试+platform sink/writer 测试共 10 passed；仍无目标列映射、结构预检，service_token 存储路径待对齐。
- 2026-12-20：data-engine batchUpsert 增加 pipeline `object_id` → classDef 声明主键属性名的填充（缺失时），平台 sink payload
  可直接带 object_id；mvnw 编译通过。values 逻辑名→DataAdapter attrs 名/系统列映射仍未做。
- 2026-12-20：155 data-engine 无法 buildx bake（缺 maven-settings secret）；零散 class 覆盖虽能启动，但遇 Sa-Token 过滤器需同时
  覆盖 BaseConfiguration（已把 X-Data-Sync-Write-Token 放行加入仓库），随后旧镜像 JSONRuleDao.adapterView(String) 缺失导致
  NoSuchMethodError——旧镜像与当前分支二进制不兼容，停止热补丁，需正规镜像构建（CI 或完整 jar 替换）。
- 2026-12-20：更正：155 data-engine 镜像 buildx 其实可成功！根因是 `/data/gewu-b-fix-src` 从 Windows 带入 CRLF：
  Dockerfile heredoc 生成脚本带 CR → export-java.sh not found，mvnw 亦坏。将 fix-src 的 mvnw/*.sh/Dockerfile 转 LF 后
  buildx 用 ~/.m2/settings.xml 正常构建（stamp 20261220-174106）；新镜像上 service token 写端点实测返回 Unknown class/无 token 302。
- 2026-12-20：sync-engine 镜像重建（stamp 20261220-174517）并 `deploy-b.sh` 重建 B 容器后，`platform_sink.py`/platform 插件清单
  已在 gewu-b-sync-api 容器内存在且可 import；还没在 155 实跑 platform 目标写入。
- 2026-12-20：新 data-engine 连共享 `ontoplato_engine` 会跑新迁移，旧 A data-engine 随即 `bad SQL grammar`/认证 502；用新镜像
  `docker compose up -d --no-build data-engine` 重建 A 容器即恢复（A session 200）。A/B 新 data-engine 可同时运行。
- 2026-12-20：platform 插件声明 target_category=database 但缺 driver.module 时创建目标 409 “目标数据库驱动未安装”；
  在 plugin.json 加 driver.module=app.targets.platform_writer 后重建 sync-engine，platform 目标可 POST 创建（201，id=2）/GET 列出/DELETE 清理。
- 2026-12-20：在 155 新建独立 DB `p4_sync_isolated`，用独立 Java probe（PostgreAdapter 直连）验证 materialize 幂等建表、
  batchUpsert 插入+更新（回读 1:new/2:b）、batchDelete 按主键删除；表已清理（运行时凭据只从部署 env 读取，不写入仓库）。
- 2026-12-20：同库 probe 验证 n:n junction relation upsert（Customer↔Order owns：materialize 建 junction，upsertRelations 两次→1，
  junction 行数=1 幂等）；已清理测试表。FK 型关系/真实 pipeline edge key 对应仍未验证。
- 2026-12-20：用户提供独立测试 PgSQL/MySQL 实例；在测试 PgSQL 上用唯一前缀 `p4r16_` 复验 materialize/upsert/update/delete 通过
  并 drop 清理。凭据仅运行时使用不写仓库；MySQL 侧尚未实现显式写。
- 2026-12-20：MysqlAdapter 增加显式 batchUpsertObjects（update + insert from dual where not exists，不依赖唯一键）与
  batchDeleteObjects（按主键 delete 列表），mvnw 编译通过；未实测 MySQL 实例、未实现 materializeSyncTarget。
- 2026-12-20（用户提醒）：写 jsonRule 不能直接改 json_rule 表/拼旧格式。最新实现是
  `AdminServiceImpl.writeJSONRule(jsonRule, domainId)`：先 `OntologyModelService.normalizeRuleAttributeTypes(jsonRule,true)`、
  `validateUniqueAttributeNames`、`validatePrimaryKey`（声明主键必须唯一、启用且为 varchar，允许隐式 key），再 `jsonRuleDao.save`；
  adapter 读模型统一走 `jsonRuleDao.adapterView(domainId)`（内部 `DslUtil.adapterView`）。本次 P4 探针只读 json_rule 辅助定位
  class 名 / 构造内存 classDef，没有写 jsonRule。
- 2026-12-20：MySQL 适配器显式写已在 <TEST_DB_HOST>:23306 测试实例验证：batchUpsert 插入+更新回读 1:new/2:b、batchDelete 余 1；
  表名大小写敏感（p4m57_Customer），结束时已 drop 清理（空库 p4_sync_isolated 保留）。materializeSyncTarget 未实现。
- 2026-12-20：补上 MySQL materializeSyncTarget（information_schema 判断建表/补缺失列/createEdgeType），重建 data-engine 镜像并在
  测试 MySQL 实测 materialize1 建表、materialize2 幂等、upsert/delete 正常；已 drop 清理。MySQL 显式写四法齐全（关系走默认 createEdge）。
- 2026-12-20：MySQL junction relation probe 实测通过（owns Customer↔Order，materialize 建 junction、upsertRelations 两次→junction=1），
  测试表已 drop。
- 2026-12-20：在 gewu-b-sync-api 容器内实测 PlatformWriteClient → gewu-b-data-engine:18087 materialize：带 token 得到
  PlatformWriteError(200, "Unknown class: [...]")；无 token 得到 PlatformWriteError(302, "platform write refused (HTTP 302)")。
- 2026-12-20：独立 domain 创建/配置：superAdmin doLogin 需 RSA(loginCode/password)；`domain/create` 的 adminPassword 需 RSA 加密；
  `businessConfig/useDataAdapter` 配 postgresql；`admin/setSchema` 需 pretty 形状（classDefs，不是裸 classDef），经 writeJSONRule 写入。
  service-token 写允许空 sandboxId（修 controller）；EpistemeRoutingAdapter 四个显式写方法委托 businessAdapter。真实 HTTP 写入在测试 PgSQL
  回读 `P4-1|new` 成功（已 drop 表）。该自建 domain 保留供后续端到端。
- 2026-12-20：platform sink 允许 sandbox_id 空（真实域）后，在 sync-api 容器实跑 `PlatformTargetSink.open/write_objects/delete_objects/finish`
  对自建 domain 成功（objects_written=3, deleted=1）；测试 PgSQL 回读 `P4S-1|alpha2`，已 drop 表。全链路：sink→client→HTTP→data-engine→adapter。
- 2026-12-20：通过 API 为自建域创建 platform 目标（sandbox_id 空），targets/{id}/test 真实 TCP probe 成功（latency 2ms），随后删除；
  连接测试从“url 非空”升级为 socket.create_connection(host,port,3s)。
- 2026-12-20：data-gov target eligibility 白名单缺 platform → not_evaluated；在 plugin_runtime_context 加入 platform 并重建 data-gov-api 后，
  对 target 先 /test 成功再创建 release（batch id=9）→ /run → progress completed 100%，但测试 PgSQL 无表/无数据，需查 data_scope/是否 sink 被调用。
- 2026-12-20：Customer identity 更新 PUT 503 modeling_decision_unavailable（建模决定签名密钥未配置）；无法通过 API 写入 identity_rule，
  未绕过。orchestrator 写入需先补签名密钥或由平台提供已完成身份/来源配置的模型。
- 2026-12-20：deploy-b.sh 中注入随机 ONTOLOGY_MODELING_DECISION_HMAC_KEY 并重建 datagov 后，PUT identity_rule→409 decision_ref→
  带 identity_decision=draft_only + ref 提交→200；三类的 identity 已写入。发布 p4-iso-test2 后 preflight 报
  identity_transition_required（需确认保留历史 ID 或全量重建）。
- 2026-12-20：真实 orchestrator 写入打通（batch 13 completed）：源库 datasource 指向可达本地 Postgres `gewu_demo_155`（customer3/sales_order4/
  inbound_order3）；identity 表达式须用 `{table.field}`（`{customer_id}` 是未知占位符）；PostgreAdapter varchar 允许非 String 值
  （null→null、其它 String.valueOf）；platform target class_names 必须含全部被同步类。测试库回读计数 3/4/3。
- 2026-12-20：关系边端到端打通（batch 18）：声明 materialize owns 关系（key customer_owns_sales_order），隔离域 relationshipDefs 用同 key FK；
  upsertRelations 需用带 jsonRule 的 adapter（getDataAdapter(domainId,jsonRuleDao.adapterView(domainId),sandbox)）；task objects_written 10 / relations_written 4。
- 2026-12-20：用户指示不走 Java data-engine。改用 sync-engine 现有 PostgreSQL sink：隔离 schema dg_rebuild_a3695... + target id=8
  (target_type=postgresql, scope Customer/SalesOrder) → batch 19 completed, objects_written=7, relations_written=4，回读 3/4 行。
- 2026-12-20：scope 选 Customer+SalesOrder；InboundOrder.external_id 缺可执行取值规则会被 postgresql sink preflight 拒绝（required_fields）。
- 2026-12-20：按用户要求清理废弃 Java data-engine 写通道/DataAdapter 显式写、data-gov eligibility 白名单、sync-engine platform target 插件与测试，
  恢复到 A 基线；保留 P1–P3 平台投影/操作与 sync-engine README/test 小改。主路线仅 Python SQL sink（batch 19 已验证）。
- 2026-12-20：补数据映射 inbound_order.external_id→InboundOrder.external_id（mapping-definitions PUT + batch-compile）并发 p4-iso-test5；
  Python PostgreSQL sink 全 scope batch 20 completed，objects_written=10/relations_written=4，schema 回读 3/3/4。

- 2026-12-21：手册 V2.0 补齐遵循 agent+skill 渐进披露：不预加载方法 Skill、不硬编码强制读 references；关键规则补进 `ontology-modeling` / `gewu-ontology-modeling` 主卡，细节放 references。
- 2026-12-21：data-gov 三类本体对象增加可选 `governance_spec`（对象/属性/关系），带 Pydantic 归一化与建议性 `governance_v2` 审查；data-engine 原生 ObjectType/Attribute/Relationship 表单、保存与回读已接入治理字段，旧格式更新保留未提交值。
- 2026-12-21：暴露视图、流程状态机、季度指标持久化、真实数据库迁移与 155 部署验证仍未完成；`coreLocked` 只是标记，不是权限/评审门禁。
- 2026-12-21：数据同步目标不再要求重复填库连接：sync-engine 通过 PLATFORM_DATABASE_URL 读取当前域 business_config（dataAdapterConnections 或 multiDataSource.dataSources），自动填 PostgreSQL/MySQL 目标；密码仅在后端解析，候选列表不回传密码。
- 2026-12-21：iframe 主线 `feature-datagov-fusion` 以最新 develop 为基线，选择性移植 V2 建模 Skill/治理元数据/审查与同步目标自动化提交；未带入 `feature-datagov-fusion-fix` 的原生工作台面板改造。两项改造在 fix 分支存在不代表在主线存在，PR 前要按分支核对。
- 2026-12-23：按用户口径，数据治理/格物模块的简体中文前端文案把「数据源」统一改为「数据来源」，避免与 OntoPlato 平台自身的数据源概念冲突；i18n key 一并重命名，API 字段、变量名和协议不改，其他语言的译文保持原意。
- 2026-12-23：用户明确：格物原生数据治理对话统一到 OntoPlato Agent Runtime，不再把需求访谈/知识提取入口路由回旧 Python Harness。落地方向为新增 `gewu-knowledge` 平台 preset + `ontoplato-gewu-knowledge` system Skill，复用 `ontoplato-gewu-modeling` 的随包 CLI 增加只读字段画像和知识资产读写；quick action 按 module/action 选择平台 preset（业务访谈/知识提取→gewu-knowledge，通用任务→regular 等，建模→gewu-modeling）。知识资产以 DataGov 的 object/relation/term/rule/flow 和 interview_note(KnowledgeSource) 为落点，不写正式本体。
- 2026-12-23：旧 DataGov Python Harness 全量盘点：29 Skills / 142 Tools（132 enabled_for_harness）。迁移判断以原生 Agent 闭环为准：通用运行时/记忆/MCP/技能与工具创建/日志排查不迁；旧 data sync Agent 脚本由平台同步服务/面板替代；核心建模/映射已有原生 Skill；本批补迁业务问题生成与验证为 `ontoplato-gewu-questions`（questions/question-save/question-paths/question-validate），P1 剩余为知识提取深水区（evidence-linked candidates/文档分片/账本）、问数语义、数据质量。清单见 docs/zh/fusion/datagov-native-tool-migration.md 与英文镜像。
- 2026-12-23（续）：问数语义迁移为原生 `ontoplato-gewu-semantics` + `semantic-context/semantics/semantic-validate/semantic-save/semantic-delete/semantic-publish`，通过新增 `/v1/analytics-semantics/context|validate|apply` 复用旧确定性适配器并保留引用/重复报告；旧契约仅支持 term/rule（不迁 metric/LLM 生成）。P1 剩余：知识提取深水区（evidence-linked candidates/文档分片/账本）、数据质量评估；P2 仍按清单。
- 2026-12-23（续2）：数据质量结果解读/定向调查迁移为原生 `ontoplato-gewu-quality` + `quality-report/findings/investigate/start/identity/finding`；新增 `/v1/quality/investigate` 复用旧确定性调查适配器，启动运行/业务键/发现处置走原生确认。不暴露源数据全量编辑等未迁工具，仍以原平台入口为准。P1 只剩知识提取深水区（evidence-linked candidates/文档分片/账本）。
- 2026-12-23（续3）：知识提取深水区迁为原生 `ontoplato-gewu-extraction` + `documents/document-chunks/extraction-input/document-structure/document-candidates/structured-facts/mining-ledger*/knowledge-save-candidates/knowledge-finalize`；新增 `/v1/knowledge/extraction/read|write/{kind}` 只白名单包装旧确定性适配器，保留 evidence_refs 拒绝与账本校验。P1 清单清零；剩余长尾（API 来源草稿、全量流程画布编辑、样例数据能力等）归 P2 不阻塞。
- 2026-12-23（快速导入第一版）：用户指出快速导入是重要能力，核对后确认此前原生只有简化上传/基础连接，AI 接入、模板表头、SQL dump 专用预检、JSON/Parquet、API onboarding 未迁移。本轮先补 `ontoplato-gewu-import` + `import-layout`/`import-file`（工作区文件≤20MB，xlsx/xls/csv/tsv/sql，原生确认+回读）；JSON/Parquet、复杂多表头、SQL 专用诊断、API onboarding 仍待补，迁移目标保持进行中。
- 2026-12-23：快速导入续：API 来源草稿→探测→提交通过 `api-drafts`/`api-draft`/`api-source-apply` 接入原生（复用现有 REST，提交用户确认）；凭据卡仍走平台现有入口。快速导入仍待补 JSON/Parquet、复杂 AI 工作簿/`import_prepared_tables`、SQL dump 专用预检诊断，目标保持进行中。
- 2026-12-23（用户纠偏）：快速导入要极简、高效、性能好，且 AI 必须会用；不堆叠专用桥接。`ontoplato-gewu-import` 默认 preload，AI 用 `import-layout`/`import-file`（.sql 也可作为文件走此入口）；移除未提交的 SQL 专用 inspect/import 重复封装，复用现有 REST。
- 2026-12-23（快速导入最终方向）：用户明确 Agent 应自己写代码解析不可预期的用户文件，再统一写入系统。原生不逐个格式写解析器；`ontoplato-gewu-import` 固化为“Agent 工作区写代码解析 → 生成标准单行表头 XLSX（一表一 Sheet）→ 自检 → import-file → 回读”。旧数据治理的 prepared-table/归一化经验保留在旧链路；原生最小入口复用现有流水线，不再增加格式化桥。
- 2026-12-23（再次纠偏，重要）：不可把用户任意格式强转 XLSX。旧 DataGov 成熟分工是 Agent 写代码整理为 Parquet（优先）/CSV/TSV + JSON manifest，调用 `import_prepared_tables` 流式分批入库；旧 `manage_source_data.import_rows` 内联 JSON 行于 2026-10-15 退役（仅≤500行手工修正）。原生尚缺 `import-tables` 桥接，步骤是接旧 `prepared_table_import`，不要重写解析器。
- 2026-12-23（完成）：原生已接旧 `import_prepared_tables` 思路：`import-tables` 接收旧 JSON manifest（`manifest_path`/内联 `tables`），Agent 代码整理 Parquet 优先/CSV/TSV/XLSX，Workbench 上传后调旧 `import_prepared_table` 流式分批入库并逐表回读；不新增格式解析器、不强转 XLSX。当前单文件≤20MB。
