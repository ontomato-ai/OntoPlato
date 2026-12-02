# 构建面板应用技术指南

**应用 ID 必须以 `app-` 开头；应用路径和入口路径一律放在 `/applications/<app-id>/` 下。**

以下命令均通过 `node <this-skill>/scripts/ontomato.mjs` 运行（`<this-skill>` 指本技能 `SKILL.md` 所在目录）：

```text
sdk current
sdk read docs/components.md
sdk read docs/components/<Name>.md
panel type <id> [--read <name>]
panel check <dir>
```

查看当前 SDK 发行信息用 `sdk current`，查看对象类型与读法/操作用 `panel type`；没有 `sdk list`，也没有顶层 `read ObjectType`。

遵循[产品层与应用组装标准](references/standard.md)与当前 SDK 文档，保持业务逻辑与权限裁决归属资源拥有者，通过发现命令与属主接口获取真实的技术名称、ID、参数与关系。新建面板从[面板开发指南](references/panel-authoring/guide.md)与[页面模板](references/templates/README.md)入手；搬迁已有页面请配合阅读[把已有页面搬进产品层](references/migrate-existing-page.md)与[应用拆解指南](references/app-standard/guide.md)。成员绑定见 [FIELDS.md](references/panel-authoring/FIELDS.md)，运行时钩子与助手交互见 [RUNTIME.md](references/panel-authoring/RUNTIME.md)。

## 连接与工作区

运行 `node <this-skill>/scripts/ontomato.mjs <command>`。JSON 参数支持内联 JSON 或 `@file`；可用 `--lang <tag>` 指定响应语言。

- **平台内运行**：宿主自动注入 `ONTOMATO_WORKBENCH_URL`、`ONTOMATO_ONTOLOGY_URL` 及会话凭据，CLI 自动解析当前工作区。直接编辑挂载的 `work/` 目录，不要将其导入自身、不要执行 `git commit`、不要写入凭据；运行时在有改动的轮次结束后自动生成一次提交（以用户请求首行作为提交说明），无改动不生成提交。
- **平台外直连**：将 `ONTOMATO_URL` 设为部署根地址（含部署前缀，或配置 `application.yml` 中的 `envUrl`），并设置 `ONTOMATO_TK`（浏览器会话令牌）或 `ONTOMATO_API_KEY`（API Key 优先）。本地预览与发布流程见[检查、预览与发布](references/panel-authoring/recipes/register-and-open.md)。

工作区即应用源码树。业务定义留在后端，不要复制到工作区充当第二事实源；下载的参考文档与临时文件放在源码树之外。

### 从已登录浏览器接入 CLI

1. 在已登录的 OntoPlato 标签页打开开发者工具：Chromium 中进入 **Application → Local Storage** 选中当前站点并复制 `data_agent_token`（也可在已认证请求的 **Request Headers → tk** 获取）。
2. 在 Bash / Zsh 中设置部署根地址并静默读入令牌后验证：

   ```sh
   export ONTOMATO_URL='https://your-host.example/your-deployment-prefix'
   unset ONTOMATO_API_KEY
   IFS= read -rs ONTOMATO_TK
   export ONTOMATO_TK
   node <this-skill>/scripts/ontomato.mjs panel type --all > /dev/null
   ```

若部署无路径前缀则仅填源地址；令牌过期后重新登录再取即可。

## 面板与应用入口

在应用中集成对话时，放置官方 `AgentChat` 组件并通过样式复写与插槽定制；缺少所需能力时向平台申请增强。

构建智能体切换器时，将官方 `AgentPicker` 投影的 `rows` 绑定到 `AgentDefinition.conversationCandidates`，并将两端的 `selected` 端口接到对话的 `agentTarget`。如需独立标题，读取 `selectedAgentDisplay` 只读输出（含 `{ id, name, icon }`）。

需要为回复提供 PDF、仪表盘、PPT 等后续动作时，优先在 `AgentChat` 配置中设 `resultActions: true`；自有按钮可调用投影 ref 的 `component.requestArtifactAction(message)`。`AgentChat` 与 `AgentArtifactPreview` 在未自定义 `#artifact-actions` 插槽时默认保留宿主提供的产物动作，自定义插槽会覆盖它，请勿重复绘制。详见[会话结果动作](references/panel-authoring/recipes/conversation-workbench.md#conversation-result-actions)。

构建管理页时，挑选匹配的[页面模板](references/templates/README.md)（多列目录配全宽详情优先选 [two-entry-catalog-detail](references/templates/two-entry-catalog-detail/README.md)），参考[管理页配方](references/management-pages.md)或运行 `panel scaffold`：

1. **先查读法与操作**：运行 `panel type <type-id>` 对照 SDK 组件数据端口。客户本体类只能经由通用读法（`query`、`record`、`form`、`createForm`）、指标视图（`MetricView`，声明 `sourceObjectTypes` 以支持写后自动刷新）和动作（`Action`，含目标动作与无目标动作）绑定；`platform:*` 类型使用平台内置读法与管理操作。
2. **遵守边界与复用顺序**：
   - 组件选型、面板 CSS 外观复写与 `config`/插槽/自定义组件的边界遵循[组件与资产复用顺序](references/panel-authoring/recipes/component-vs-panel-responsibility.md#组件与资产复用顺序权威规则)。
   - 公开状态与扁平 URL 参数遵循[公开状态与 `deepLink` 规则](references/panel-authoring/recipes/url-parameters.md#公开状态与-deeplink-规则权威规则)。
   - 面板仅负责布局（`@container`/Flex/Grid、`<two-pane-layout>`、`<page-header>`）与联动（`usePanelFormDraft`、`usePanelOutput`、`usePanelContext().notify()`），禁止读取原始业务记录字段、业务计算、直接 `fetch`/`XMLHttpRequest` 及第三方 UI 标签（`el-*`、`--el-*`、`v-loading`、`element-plus`）。
3. 运行 `panel check <目录>` 校验源码、声明与绑定。
4. 保留源码提交，在应用构建器中预览，并在用户确认后通过页面发布。

| 命令 | 说明 |
| --- | --- |
| `sdk read docs/components.md` | 面板可用组件分组概览（每个组件一行） |
| `sdk read docs/components/<Name>.md` | 单个组件完整说明（数据端口、配置、展开类型、输出、插槽、事件与本版公开样式部件） |
| `sdk read docs/components/ui-primitives.md`、`docs/components/theme-tokens.md` | `<sdk-*>` 界面件、`v-sdk-*` 指令与 `--sdk-*` 主题变量 |
| `sdk read components.json` | 当前 SDK 的机器可读组件、界面件与主题变量目录 |
| `sdk icons` | 当前 SDK 可用于应用的图标列表 |
| `component list` / `component read <id>` | 列出或读取当前域已登记的自定义组件及其当前修订号 |
| `component register <dir> [--revision <n>]` | 从 `component.json`、`component.html` 与可选 `component.mjs` 登记或更新域组件（首次登记需提供 `publicationAccess`） |
| `panel type <type-id> [--read <name>]` | 查看对象类型读法、参数、`resultSchema` 与操作；`panel type --all` 导出完整类型表供离线校验 |
| `panel delete application\|panel <id>` | 通过属主删除试制应用或面板 |
| `panel projections [--q <text>] [--component <id>] [--object-type <typeId>] [--scope all\|mine\|shared] [--sort updated\|name] [--limit <n>] [--cursor <token>]` | 先全量过滤再分页检索已授权投影 |
| `panel projection <id>`、`panel get <id>` | 读取已授权投影或面板定义（含当前修订号） |
| `panel applications`、`panel uses <applicationId>` | 查看应用导航目录与可见入口关系 |
| `panel scaffold <type> <dir> [--id <app-id>] [--operation <id>] [--batch <id>]` | 按类型表生成目录页 + 详情页脚手架 |
| `panel check <dir> [--sdk-dir <release-dir>]` | 校验应用源码与绑定；带 `--sdk-dir` 时离线校验并列出未解析引用 |

### 自定义域组件

仅在官方组件、样式复写、`config` 与插槽均无法满足时，通过 `node <this-skill>/scripts/ontomato.mjs component register <directory>` 登记单个域组件（自动写入 `domain-component:<uuid>`），在 `panel.json` 的 `manifest.components` 声明并放入官方组件插槽（完整示例见[列表插槽与行操作](references/panel-authoring/recipes/list-slots-and-row-operations.md)）。首次登记须在 `component.json` 设置 `publicationAccess`（`{"kind":"domain"}` 或 `{"kind":"policy","policyId":"..."}`），带 `--revision <n>` 更新时省略。第三方组件包上传目前不对作者开放（`sdk package <name>` 为只读查看）。

`component.json` 核心契约（无顶层 `description`，无 `declaration.visibility`）：
- 顶层含 `name`、`publicationAccess`（仅创建必填）与 `declaration`；HTML/JS 由同目录 `component.html` 与可选 `component.mjs` 读取。
- `declaration` 必填 `role`（`"presentation" | "input" | "action"`）、`meaning` 与 `ports`（`{ "props": [], "events": [], "slots": [] }`）；创建时分配 `componentId`，更新时必填。
- `config`、`operations` 与可选 `bindsElement` 为数组（空时填 `[]`）；`data`、`inputs`、`outputs` 与可选 `readOnlyOutputs` 为对象（插槽专用组件省略 `data`，独立投影组件保留 `data` 至少为 `{}`）。
- `data.<key>.results` 必须使用 `panel type` 返回的真实结果 ID（如 `"panelRecord"`、`"panelRecordList"`、`"panelRecordQuery"`、`"panelRecordForm"`、`"panelGroupCounts"`、`"panelMetrics"`）。

```json
{
  "name": "ExampleBadge",
  "publicationAccess": { "kind": "domain" },
  "declaration": {
    "role": "presentation",
    "meaning": "展示单个格式化状态徽章",
    "config": [],
    "inputs": {},
    "outputs": {},
    "readOnlyOutputs": {},
    "operations": [],
    "ports": { "props": [], "events": [], "slots": [] }
  }
}
```

## 应用源码结构

平台项目与本地开发共用同一套目录结构，可从[页面模板](references/templates/README.md)或 `panel scaffold` 起步：

```text
application.json
panels/
  <panelId>/
    panel.json
    panel.html
    panel.mjs     # 可选
    panel.css     # 可选，独立样式表
    recipes.md    # 可选
projections/
  <projectionId>.json
assets/
  <图片或视频文件>
```

- `application.json` 存放完整应用定义：`declaration` 含多语言 `names`/`descriptions`、`icon`（从 `sdk icons` 选取，如 `"app-window"`；`"chat"` 与 `"settings"` 仅限平台内置）与 `groups`；`entry` 仅含 `path` 与 `renderer: "panels"`（**严禁写 `entry.home` 或 `entryKey`**，由平台按已准入 `panelUses` 派生）；保留 `panelUses` 及存在的 `allowStandalone`、`framePanelId`、`theme`、`delivery`。
- `panels/<panelId>/panel.json` 在应用目录树中必须包含 `name`、`description`、`visibility`（`"private"` 或 `"domain"`，禁止 `publicationAccess`）与 `manifest`（可选 `template`、`theme`、`content.messages`）；`manifest.members` 通过 `target: { projectionId: "…" }` 放置正式投影或按 ID 引用面板（简写内联成员仅用于平台内置面板与旧单面板登记材料）。
- `projections/<projectionId>.json` 存放本应用自有投影的完整定义；跨应用复用时在消费方仅引用已登记的面板 ID 或投影 ID，不复制源码。
- 每个 `panelUse` 含稳定 `id`、域内唯一 `pageKey`、`panelId`、`path` 与多语言 `names`；详情页等不进菜单的入口设 `inMenu: false`；首次发布用 `initialOpenEntryIds` 指定默认向域成员开放的入口 ID（空数组表示默认受限）。

### 应用静态资源

本应用自有的图片或视频直接放在源码根目录 `assets/` 下（无需另写清单）。当前支持 PNG、JPEG、WebP、GIF 与 WebM（SVG 保持内联），单文件上限 8 MiB、应用源码总量上限 20 MiB。在静态 HTML（`src`、`poster`、`srcset`）或 CSS `url(...)` 中一律以字面量 `app-asset:assets/<path>` 引用，不支持在脚本中动态拼接。其他应用复用该面板时必须同时提供同名 `assets/<path>` 文件。

### 检查、预览与发布

运行 `panel check <应用根目录>` 校验源码、绑定与静态资源（`--sdk-dir` 支持离线校验并用 `unchecked` 报告未解析引用；`--type-table` 同时核对属主操作声明）。组件页与 `components.json` 中的驼峰 `config` 键与 `panel check` 完全同源，若报未公开键请按报错里的 `documented config keys` 修正。

在应用构建器中检查候选版本并保留源码提交，通过页面已登记的**发布（Publish）**操作上线；若平台报告存在漂移（drift），先执行**同步（Sync）**并在源码中解决冲突后再发布。发布后打开已声明入口验收实际页面。

兼容旧单面板根目录（`panel.json` + `panel.html` + `registration.json`）的约束（每份材料仅限一个面板、子面板先登记、更新带当前 `revision` 等）见[检查、预览与发布](references/panel-authoring/recipes/register-and-open.md)。内置面板校验见[平台页面改造](references/platform-development.md#check-built-in-panels)。

## 发现与保存业务能力

| 命令 | 用途 |
| --- | --- |
| `dataset-desc`、`classes` | 查看当前域及可用对象类 |
| `schema <class> ...`、`relationships <class> ...` | 查看技术属性、类型与真实关系映射 |
| `distinct-values <class> <attribute> [--like <pattern>] [--limit <n>]` | 在当前用户权限下查询单属性去重值 |
| `execute-dsl <json or @file>` | 在当前用户权限下按 `ontoplato-query` DSL 规范查询实时数据 |
| `function list/get/save/delete` | 管理 Function 定义（`OPERATION_READ` / `OPERATION_WRITE`） |
| `metric-view find/get/generate/save/publish/delete` | 发现、沙箱校验（`generate [--save]`）、保存、发布与删除 MetricView |
| `action context` / `action find/get/save/trial/publish/delete/re-explain` | 查看 Python 协议与 helper、保存草稿、沙箱试跑、发布与重解 Action |
| `metric-view execute <id> [<params>] [--binding <id>]` | 执行指标视图读取数据 |
| `action execute <id> [<params>] [--file <path> ...]` | 在授权范围内执行业务写动作（文件走 multipart，向量参数用 `{className, attrName, text, fileId, uploadFile}`） |

优先复用已有指标与动作。新建 Action 严格遵循单一路线的三步闭环：

1. **保存草稿（`action save`）**：立即保存为 `PENDING_REVIEW` 并在后台生成代码解释；创建省略 `id`，更新传 `id`；切勿直接传 `status: "PUBLISHED"`。顶层必须包含内嵌 `function` 对象及目标对象类 `target`（`keyParameter` 必须对应 `function.parameters` 中声明的 `TYPE_STRING` 参数）。最小完整 JSON 样例：

```json
{
  "name": "update_org_name",
  "description": "按主键更新组织名称",
  "target": { "className": "org", "keyParameter": "org_id" },
  "function": {
    "name": "update_org_name_fn",
    "description": "更新组织名称",
    "operation": "OPERATION_WRITE",
    "parameters": [
      { "name": "org_id", "type": "TYPE_STRING", "description": "组织主键" },
      { "name": "name", "type": "TYPE_STRING", "description": "新组织名称" }
    ],
    "files": [
      {
        "path": "main.py",
        "content": "# ontomato-python:2\nfrom query_runtime import update\n\ndef main(params):\n    update('org', {'name': params['name']}, {'field': 'id', 'operator': '=', 'value': params['org_id']})\n    return {'ok': True}\n"
      }
    ]
  }
}
```

2. **沙箱试跑（`action trial <id> [--sample <JSON|@file>] [--parameters <JSON|@file>]`）**：调用 `POST /action/trial`，在隔离业务库沙箱中加载样本、校验前置条件、执行并按规范摘要 `(domainId, codeHash, target, parameters)` 记录试跑回执后自动销毁沙箱。修改代码、目标或参数声明后须重新试跑。
3. **发布门禁（`action publish <id>`）**：通过 `POST /action/setStatus` 发布前，需在 `action get <id>` 中确认当前 `codeHash` 已有非空 `codeSegments` 且 `trialStatus === "passed"`（解释尚未就绪可运行 `action re-explain --missing --id <id>`）。
4. **角色执行授权（绑定到面板前的必经前提）**：Action 发布后默认尚未授予任何角色执行权——未授角色前，`action execute` 会返回 `403 ACTION_NOT_GRANTED`，`panel type <class>` 不会在 `operations` 中暴露该 Action，将其绑定到 `ObjectForm` 也会在 `panel check` 时报 `not declared in the type table`。请先按 `ontoplato-permission` 的 `postType=3` 路径，在治理页 `/permissions/policies`（平台内可配合 `ontoplato-page-operator` 填表并交用户确认）为目标角色授予该已发布 Action 的 `EXECUTE` 权限，再运行 `panel type` 与 `panel check`。若对象类当前没有任何已授权写 Action，`panel scaffold` 只会生成 `ObjectSummary` 只读详情页而非 `ObjectForm` 编辑表单。

Action 编排 Praxis 流程时，使用 `query_runtime` 的 `praxis_*` 脚手架与平台注入的 `ONTOMATO_PRAXIS_URL` / `ONTOMATO_CALLER_TK`（绝不把 caller token 写入 `function.parameters`、日志、本体对象或返回值），详细输入输出与幂等查询模式见 `ontoplato-workflow-admin` 技能的 `references/praxis-helpers.md`。

## 智能体委派

在平台对话中，使用原生 `agent` 工具或 `node <this-skill>/scripts/ontomato.mjs agent <command>`，后者沿用当前运行权限并受相同的预览写保护限制。

## 命令输入与失败契约

位置参数（名称、ID、路径等）均为字符串；无方括号为必填，有方括号为可选。JSON 仅解析一次，缺字段或类型错误会直接以属主字段名和错误提示非零退出。导入类命令需同时检查返回的 `failures` 而不仅是 HTTP 状态。

| 命令组 | JSON / 参数与默认值规则 |
| --- | --- |
| `schema`、`relationships` | 至少一个类名，以 `classNames: string[]` 发送。 |
| `execute-dsl` | 必填 DSL JSON，遵循 `ontoplato-query` 规范。 |
| `function list/get/save/delete` | `list` 过滤默认 `{}`；`READ`/`WRITE` 使用 `files` 与顶层 `parameters`（无布尔参数类型）。 |
| `metric-view generate` | 必填完整 MetricView 定义 JSON；带 `--save` 持久化通过校验的定义。 |
| `action trial` | 必填已保存 `<id>`，可选 `--sample`（省略默认空样本，仅允许纯计算）与 `--parameters`；`passed === false` 时非零退出。 |
| `action` / `metric-view` `execute` | 必填 `<id>`；仅零参数资产可默认 `{}`，其余须补齐全部声明键（允许 `null`，保留 `""` 与 `0`，缺键报 `Missing parameter: <name>`）。 |
| `sdk current/read` | `read` 必填相对于当前 SDK 发行目录的文件路径。 |
| `component list/read/register` | `read` 必填 `domain-component:<uuid>`；`register` 必填目录，更新带 `--revision <n>`。 |
| `panel check` | 必填目录；旧单面板模式配 `--material`；离线校验配 `--sdk-dir`（及可选 `--type-table`）。 |
| `workspace list/commits/sessions/tree/create/get/rename/delete/content/diff/restore/import` | 除 `list` 外均须传所需 ID/路径/提交信息；不自动臆造缺失 ID 或 commit。 |

Python helper 模块由平台在执行 Action 时注入（不随技能包分发），通过 `action context` 阅读协议与 helper 说明。写 helper 的 `where` 必须是非空条件对象（绝不能是数组）；`appendVector` / `updateVector` 必填非空 `text`（省略 `fileBase64` 时以 UTF-8 文本落盘为附件，提供 `fileBase64` 时仍需 `text` 用于向量化）。

## 预览写保护与动作试跑样本

应用与面板预览（以及预览中打开的对话和委派智能体）按当前用户权限读取实时数据，但**禁止任何正式业务写入**，违者返回 `PREVIEW_WRITE_FORBIDDEN`（禁止执行 Action、立即触发器、发起/推进流程或写正式对象/向量；定义保存/发布/删除与工作区文件编辑仍按常规权限放行）。验证 Action 行为请使用 `action trial`，完整样本格式如下（替换为你当前本体 `schema` 中的真实类名与字段名）：

```json
{
  "objDatas": [{
    "className": "celestial_body",
    "rows": [
      {"id": "e2e-body-1", "name": "Sample A", "description": "Original A"},
      {"id": "e2e-body-2", "name": "Sample B", "description": "Original B"},
      {"id": "e2e-body-3", "name": "Sample C", "description": "Original C"}
    ]
  }],
  "relDatas": [],
  "vectorDatas": []
}
```

向量样本项使用 `{className, objectId, attrName, text}`。真实业务写入行为须在发布后的正式面板与目标用户权限下验收。
