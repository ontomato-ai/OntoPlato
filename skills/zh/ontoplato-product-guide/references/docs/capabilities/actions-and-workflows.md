# 动作与工作流

需要对业务对象发起写入、编排审批或业务流程，或者安排平台按时间自动跑任务时，读本页。

## 三种执行能力怎么区分

| 能力 | 用来做什么 |
| --- | --- |
| 动作（Action） | 对指定业务对象执行一次受权限控制的业务操作（如创建、更新、状态变更、附件上传） |
| 工作流（Workflow） | 用节点和迁移边编排顺序、分支、退回、并行、逐项办理与人工/服务/Agent 承办，并管理草稿与当前生效版本 |
| 任务触发（Trigger） | 按时间、人工操作或外部事件启动动作、工作流、应用能力或 AgentMailbox；外部事件统一使用 CloudEvents |

在 **本体管理器 → 能力层 → 能力图谱** 中可以一屏查看主体、角色、动作、工作流、任务触发、指标视图、函数与技能之间的关联全貌。

## 执行已有动作

发起写入前，先确认目标域和要操作的具体对象。外部 Agent 可以按本仓 `skills/zh/ontoplato-workflow-operator/SKILL.md` 技能查出当前身份有权执行的动作和提交入口，始终用调用者自己的身份提交，不要借用他人凭据绕过授权。

- **读写授权边界**：动作代码包（统一多文件结构，入口 `main.py`，支持 `TYPE_FILE` 文件参数）在发布时由代码解读锁定写入范围；执行时读操作遵循执行人自身的数据权限，写操作按已发布的写入范围与动作执行权限裁决。
- **文件参数（`TYPE_FILE`）**：写动作默认支持单个最大 500 MiB（按文件原始字节计）的上传输入，部署侧可在 `.env` 中通过 `ACTION_FILE_MAX_MIB` 与可选的 `ACTION_FILES_TOTAL_MAX_MIB` 统一调整并重建 `data-engine` 生效（见[配置 OntoPlato](../deployment/configuration.md)）。运行时通过流式传输落盘到工作区相对路径 `_uploads/<paramName>/<sanitizedName>`，执行结束后自动清理；处理大文件时建议在 Python 动作中按块流式读取，避免整份读入内存触及沙箱内存上限。
- **上传到本体增强知识库**：写动作可以调用 `query_runtime.knowledge_upload(file_path, metadata, idempotency_key, wait=False)` 上传一个 `TYPE_FILE` 输入。文件路径必须是当前执行的 `_uploads/` 暂存路径；元数据至少包含 `space_id` 和 `title`，`idempotency_key` 应在重试时保持不变。宿主通过当前调用者身份调用知识库上传服务，仍由知识空间贡献权限与上传大小限制裁决；动作代码不读取或转发调用凭据。默认返回后台处理结果，传 `wait=True` 才等待入库流程完成。Action 沙箱试跑不会开放该上传能力，避免试跑写入真实知识空间。
- **绑定并追加对象属性的知识文档**：写动作可以用 `query_runtime.knowledge_bind_attribute(class_name, object_id, attribute_name, document_id, space_id)` 把已有知识文档绑定到任意对象实例属性，再用 `query_runtime.knowledge_append_attribute(class_name, object_id, attribute_name, section_title, content, idempotency_key, wait=False)` 读取已绑定文档的当前 Markdown 或文本版本，追加一段带标题的内容并发布新版本。内容如何组织由动作决定；`idempotency_key` 应在重试时保持不变，`wait=True` 等待发布完成。宿主沿用调用人对对象行、属性、知识空间和文档的权限并检查版本冲突；试跑返回模拟回执，不写真实知识空间。知识库写入与本体保存没有共用事务，动作需要自行处理后续失败并保持重试幂等。
- **读取已挂接的原件**。Python 动作或读函数用 `query_runtime.readVectorFile(className, attrName, objectId, fileId)` 返回原始字节。四项均必填。先从对象的向量属性中选中附件，取其 `path` 最后一段作为 `fileId`，保留存储后缀。执行者需能读取该行和该属性明细，文件须仍挂在本次执行所在域或试跑沙箱的该对象上。读取走平台内部通道，无需出网放行。原件大小受执行内存限制。
- **对外与内网访问边界**：动作在网络隔离的沙箱内运行，访问外部或企业内网 HTTP/HTTPS 服务须遵守运行时注入的环境代理（`HTTP_PROXY` / `HTTPS_PROXY`），并在 **系统设置 → 连接 → 沙箱出网** 放行对应域名、IP 或网段（访问普通私网 IP 须在部署级开启 `allowPrivateNetworks`；部署自身容器网段、回环、链路本地、云元数据地址与单标签内部主机名始终永久禁止）。动作代码中不得显式关闭代理（例如 `urllib.request.ProxyHandler({})`、`requests` 的 `trust_env = False` 或 `proxies={}`），平台不为绕过代理的直连写法做透明拦截；未限定 HTTP 方法的规则会通过 `CONNECT` 原样转发 HTTPS，动作代码自带的私有 CA 证书校验照常生效。
- **验证写入结果**：提交成功后，打开 **对象浏览器** 找到目标对象，核对字段或状态是否确实已更新。

## 定义与办理工作流

- **编排与激活（流程管理员）**：带 `process_admin` 能力的 Agent 按本仓 `skills/zh/ontoplato-workflow-admin/SKILL.md` 通过 Skill/API 创建和修改 `ontomato.workflow.v2` 定义。**本体管理器 → 能力层 → 工作流** 负责查看发布版或草稿的有向图、打开节点和边的配置，以及从草稿发布；本轮不提供完整的人工图编辑器。
- **可以表达的流程结构**：顺序、条件路由、默认分支、并行分支与汇合、业务退回和回环、定时等待、人工待办超时、子流程边界、单人、角色池、全员、按输入项展开、按上游结果展开、全部/任一/法定人数/百分比汇合。业务 `rejected` 作为节点结果沿回边继续同一 Run，不等同于运行失败；人工待办超过节点声明的处理期限后，由系统记录 `timed_out`、关闭未处理工作项并沿超时边继续。
- **工作项而不是单一承办人**：节点只声明承办范围和完成策略，运行时分化为独立 WorkItem。每个人、每个对象或每个上游结果都有各自的提交、产出、指派和历史，验收节点可以等待一组 WorkItem 全部完成后再办理。
- **人工、服务与 Agent 统一办理**：人工 WorkItem 由当前承办人用自己的凭据办理；服务节点按声明执行身份运行；Agent 可以只负责决定承办人，也可以直接承办 WorkItem，或在缺少信息时进入 `waiting_input` 并由原 Agent 会话继续回答。发起工作流（手动发起与任务触发）共用同一条规则——由工作流起始步骤的准入权限决定（含隐式域全员角色 `domain_member`）；推进至下一节点时，按角色、指定主体或域内任意成员均由流程执行面以服务身份统一解析候选主体，不借用当前办理人的成员目录权限。
- **自动生成待办与单据详情指标**：当工作流定义了运行契约（`runContract`）时，每次激活（含重新激活）会自动生成或刷新两个系统指标视图（**我的待办** 与 **单据详情**）供问数和个人看板使用，并向域成员开放使用权（具体可见单据和字段仍受数据权限和步骤角色约束，如需收紧范围应调整数据权限或流程角色而非手工回收这两个指标视图的使用权）。该生成依赖本域向量模型就绪；若因向量模型未配置等原因未能生成，流程仍会激活并在激活提示中列出具体原因。
- **日常办理（业务经办人）**：经办人使用自己的账号登录，直接在默认“智能助手”里查看待办并审批（外部 Agent 同样按本仓 `skills/zh/ontoplato-workflow-operator/SKILL.md` 的 `inbox` 与 `decide-item` 办理）；待办以 Praxis 的 WorkItem 为准，上述“我的待办”指标视图仅用于问数与个人看板展示。
- **流程执行面（Praxis）前提与当前边界**：
  - 跑通真实流程执行需要站点启用可选服务 **Praxis**（在 `.env` 配置 `COMPOSE_PROFILES=praxis`，单实例承接站点内全部已开通域；未启用时启动流程的触发会在运行历史记录失败原因，不影响其他功能）。
  - 执行面全部业务读/写接口均强制校验调用方凭据（`tk` 或 `X-API-Key`）与域归属。运行中的 WorkItem、节点实例、迁移、产出和 Agent 执行都写入按域隔离的账本；业务对象上的状态与承办人只是可选投影，流程是否继续以账本事实为准。
  - Workflow 和 Trigger 维护页用于理解定义与运行，不是定义写入入口。Trigger 页面只保留查看、运行记录和启用/停用；创建、修改、删除由 `process_admin` Skill/API 完成。
  - 需要无人值守执行时，Praxis 按域和主体向平台换取内部凭据，不保存平台用户密码。单个后台 worker 的下游暂时不可用不会使整个执行面退出。

### 恢复执行中断的人工决定

人工 WorkItem 的执行进程停止后，工作项可能仍为 `running`。普通 tick 不会自动重放 Action，因为下游业务写入可能已经成功。应先核对业务结果，并确认 Action 使用相同 Run 和 WorkItem 标识重复执行时不会产生重复写入。

原办理人可以用自己当前有效的域凭据，向 `POST /runs/:runId/work-items/:workItemId/decide` 提交已保存的决定，并增加 `retryInterrupted: true`：

```json
{"decider":"alice","verdict":"approve","comment":"accept original work","retryInterrupted":true}
```

重试必须保持原决定的办理人、结论和备注完全一致。接口等待 Run 执行锁，并重新核对当前承办人与办理资格。中断的人工工作项在仍有效的节点中从 `running` 回到 `submitted`，保留原标识、输入和决定，并通过 `work-item.retry-requested` 记录之前的执行次数。下一次执行正常递增次数，继续使用原调用方注册和 Case 授权路径。已处于 `submitted` 的决定继续执行，不重复记录决定事件；已完成或已拒绝的工作项原样返回，不再执行。已失败、已取消的工作项和已关闭的节点不会重新打开。不带该标记时保持原有提交行为。

这是针对可安全重复执行 Action 的显式恢复操作，不保证任意 Action 恰好执行一次。不要通过修改账本或脱离工作流执行 Action 来修复工作项。

<a name="schedule-work"></a>

## 安排任务触发

从侧栏点击 **任务触发**，或经 **本体管理器 → 能力层 → 任务触发** 进入（两个入口打开同一份只读定义和运行记录）。

1. **核对来源**：Trigger 的来源可以是时间表、人工调用或事件。事件入口支持 HTTP、Kafka、RabbitMQ、ActiveMQ 以及平台领域/Agent 信号；HTTP 和 MQ 使用同一种 CloudEvents 1.0 消息。
2. **核对启动目标**：目标可以是动作、工作流、应用能力或 AgentMailbox。启动执行人和工作流业务发起人可以不同；Workflow 保留真实 requester，并按与手动发起相同的工作流起始步骤准入规则校验 Trigger executor。
3. **查看与启停**：维护页展示定义、来源、目标、参数、执行身份、下次运行和历史；可启用或停用已发布定义，但不新建、编辑或删除定义。需要变更时由 `process_admin` Agent 通过 Skill/API 写入并发布。
4. **手动试跑与查看历史**：有触发使用权和目标权限的用户可手动运行一次，运行记录记实际点击人。最终状态以触发运行历史和对应 Workflow Run 账本为准；结果邮件是尽力发送。

MQ 连接和凭据归使用方所有，按 Trigger 的 `ingress.kind` 配置；产品提供协议适配器，不部署 Kafka、RabbitMQ 或 ActiveMQ broker。

HTTP 事件入口默认要求登录令牌或 API Key，调用人须有这条 Trigger 的使用权限。把 `ingress.access` 设为 `public` 并给出 `ingress.maxPerMinute` 后，不登录也能向 `POST /api/data-query/platform/triggers/{triggerId}/events` 投递事件：平台以 Trigger 执行人的身份运行，能做的事不超过执行人的权限，响应只含运行编号 `id`（等于 CloudEvent 的 `id`）和 `status`。超出每分钟上限返回 `429`（`RATE_LIMITED`），事件超过该入口的请求体上限（默认 64 KiB，管理员可按需设置 `ingress.maxEventKiB`，最大 65536 KiB）返回 `413`（`EVENT_TOO_LARGE`）。发布免登录 Trigger 需要任务触发的管理更改权限（`trigger.lifecycle.change`）；建议为这个入口单独建一名执行成员，只授它启动目标所需的最小权限。

如果从旧版本升级并存在存量定时任务，升级前需先执行离线转换，详见[将存量定时任务升级为统一任务触发](../deployment/platform-schedules-upgrade.md)。
