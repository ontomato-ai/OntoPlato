# 构建面板应用技术指南

本文是 [SKILL.md](SKILL.md) 的技术细节：连接方式、命令、应用源码结构与发布。命令均通过 `node <this-skill>/scripts/ontomato.mjs <command>` 运行（`<this-skill>` 指 `SKILL.md` 所在目录）。

## 连接与工作区

运行 `node <this-skill>/scripts/ontomato.mjs <command>`。JSON 参数支持内联 JSON 或 `@file`；可用 `--lang <tag>` 指定响应语言。

- **平台内运行**：宿主自动注入 `ONTOMATO_WORKBENCH_URL`、`ONTOMATO_ONTOLOGY_URL` 及会话凭据，CLI 自动解析当前工作区。直接编辑挂载的 `work/` 目录，不要将其导入自身、不要执行 `git commit`、不要写入凭据。用 `commit_files` 提交（路径相对于 `work/`），规则见 [SKILL.md 预览、发布与同步](SKILL.md#预览发布与同步)。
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

## 命令

| 命令 | 说明 |
| --- | --- |
| `sdk read docs/components.md` | 面板可用组件分组概览（每个组件一行） |
| `sdk read docs/components/<Name>.md` | 单个组件完整说明（数据端口、配置、展开类型、输出、插槽、事件与本版公开样式部件） |
| `sdk read docs/components/ui-primitives.md`、`docs/components/theme-tokens.md` | `<sdk-*>` 界面件、`v-sdk-*` 指令与 `--sdk-*` 主题变量 |
| `sdk read components.json` | 当前 SDK 的机器可读组件、界面件与主题变量目录 |
| `sdk icons` | 当前 SDK 可用于应用的图标列表 |
| `component list` / `component read <id>` | 列出或读取当前域已登记的自定义组件及其当前修订号 |
| `component register <dir> [--revision <n>]` | 从 `component.json`、`component.html` 与可选 `component.mjs` 登记或更新域组件（首次登记可设 `publicationAccess`，默认 `{"kind":"self"}`） |
| `panel type <type-id> [--read <name>]` | 查看对象类型读法、参数、`resultSchema` 与操作；`panel type --all` 导出完整类型表供离线校验 |
| `panel delete application\|panel <id>` | 通过属主删除试制应用或面板 |
| `panel projections [--q <text>] [--component <id>] [--object-type <typeId>] [--scope all\|mine\|shared] [--sort updated\|name] [--limit <n>] [--cursor <token>]` | 先全量过滤再分页检索已授权投影 |
| `panel projection <id>`、`panel get <id>` | 读取已授权投影或面板定义（含当前修订号） |
| `panel applications`、`panel uses <applicationId>` | 查看应用导航目录；`panel uses` 只列调用者自己能进入的入口，不能用来核对入口声明（本应用的入口以 `application.json` 为准） |
| `panel scaffold <type> <dir> [--id <app-id>] [--operation <id>] [--batch <id>]` | 按类型表生成目录页 + 详情页脚手架（详情入口声明 `detailOf` 指向目录入口，`initialOpenEntryIds` 只列目录入口）；只为带 `form.save` 的平台类型生成编辑/新建表单，客户类只生成只读页 |
| `panel check <dir> [--sdk-dir <release-dir>]` | 校验应用源码与绑定；带 `--sdk-dir` 时离线校验并列出未解析引用 |

### 自定义域组件

仅在官方组件、样式复写、`config` 与插槽均无法满足时，通过 `node <this-skill>/scripts/ontomato.mjs component register <directory>` 登记单个域组件（自动写入 `domain-component:<uuid>`），在 `panel.json` 的 `manifest.components` 声明并放入官方组件插槽（完整示例见[列表插槽与行操作](references/panel-authoring/recipes/list-slots-and-row-operations.md)）。首次登记可在 `component.json` 设置 `publicationAccess`（默认 `{"kind":"self"}`，可选 `{"kind":"domain"}`，具备「权限与策略管理·更改」时另可选 `{"kind":"policy","policyId":"..."}`），带 `--revision <n>` 更新时省略。第三方组件包上传目前不对作者开放（`sdk package <name>` 为只读查看）。

`component.json` 核心契约（无顶层 `description`，无 `declaration.visibility`）：
- 顶层含 `name`、可选 `publicationAccess`（仅创建生效，默认 `{"kind":"self"}`）与 `declaration`；HTML/JS 由同目录 `component.html` 与可选 `component.mjs` 读取。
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

- `application.json` 存放完整应用定义：`declaration` 含多语言 `names`/`descriptions`、`icon`（从 `sdk icons` 选取，如 `"app-window"`；`"chat"` 与 `"settings"` 仅限平台内置）与 `groups`；`entry` 仅含 `path` 与 `renderer: "panels"`（**严禁写 `entry.home` 或 `entryKey`**，由平台派生）；保留 `panelUses` 及存在的 `allowStandalone`、`framePanelId`、`theme`、`delivery`。
- `panels/<panelId>/panel.json` 在应用目录树中必须包含 `name`、`description`、`visibility`（`"private"` 或 `"domain"`，禁止 `publicationAccess`）与 `manifest`（可选 `template`、`theme`、`content.messages`）；`manifest.members` 通过 `target: { projectionId: "…" }` 放置正式投影或按 ID 引用面板（简写内联成员仅用于平台内置面板与旧单面板登记材料）。
- `projections/<projectionId>.json` 存放本应用自有投影的完整定义；跨应用复用时在消费方仅引用已登记的面板 ID 或投影 ID，不复制源码。同一个域内面板 ID 和投影 ID 共用一个 ID 空间，面板和投影不能同 ID。
- 每个入口（`panelUse`）含稳定 `id`、域内唯一 `pageKey`、`panelId`、`path` 与多语言 `names`（必填，菜单、页面目录和权限策略都用它显示）。
- **进不进菜单和谁能进是两回事；详情入口跟着所属列表走。** `inMenu: false` 只让入口不出现在应用菜单；从目录/列表打开的详情入口须同时声明 `detailOf: "<同应用内列表入口 id>"`（不可指自己、不可链式指向另一个详情、不可指向不存在或跨应用入口）。声明 `detailOf` 后，该详情入口不再单独授权，进入准入跟随所属列表的入口授权，其依赖面板、投影与智能体也归并到所属列表下。普通无菜单入口（未声明 `detailOf`）仍按自身入口授权判定；进菜单、应用拥有者、域管理员都不会因此放行。
- **`initialOpenEntryIds` 只在首次发布（创建应用）时生效**：只能填可独立授予的入口（不要填声明了 `detailOf` 的详情入口，开放列表时会自动带出详情的依赖）。所列入口向本域全体成员开放；登记人无权授予的依赖对象不会授予，回执写明实际给了什么与没给什么，之后由管理员在权限策略「入口」页签查看缺口并补上。空数组表示全部受限。应用创建后再发布会忽略该字段，之后新增的可授入口由管理员在权限策略里授权。

### 应用静态资源

本应用自有的图片或视频直接放在源码根目录 `assets/` 下（无需另写清单）。当前支持 PNG、JPEG、WebP、GIF 与 WebM（SVG 保持内联），单文件上限 8 MiB、应用源码总量上限 20 MiB。在静态 HTML（`src`、`poster`、`srcset`）或 CSS `url(...)` 中一律以字面量 `app-asset:assets/<path>` 引用，不支持在脚本中动态拼接。其他应用复用该面板时必须同时提供同名 `assets/<path>` 文件。

### 检查、预览与发布

运行 `panel check <应用根目录>` 校验源码、绑定与静态资源（`--sdk-dir` 支持离线校验并用 `unchecked` 报告未解析引用；`--type-table` 同时核对属主操作声明）。组件页与 `components.json` 中的驼峰 `config` 键与 `panel check` 完全同源，若报未公开键请按报错里的 `documented config keys` 修正。

在应用构建器中预览候选版本，经用户同意后通过页面已登记的**发布（Publish）**操作上线（默认在对话里确认，全自动会话免确认）；若平台报告存在漂移（drift），先执行**同步（Sync）**并在源码中解决冲突后再发布。发布后打开已声明入口验收实际页面。

- **平台内运行**：发布只包含已提交的内容，未提交的改动不会被发布；发布表单不选提交即发布最新一次提交。
- **平台外运行**：`panel check` 零报错后运行 `panel register <应用目录>`，源码作为该应用的应用构建器项目的新提交按同一规则发布，见[检查、预览与发布](references/panel-authoring/recipes/register-and-open.md)。

兼容旧单面板根目录（`panel.json` + `panel.html` + `registration.json`）的约束（每份材料仅限一个面板、子面板先登记、更新带当前 `revision` 等）见[检查、预览与发布](references/panel-authoring/recipes/register-and-open.md)。内置面板校验见[平台页面改造](references/platform-development.md#检查内置面板)。

## 发现与保存业务能力

| 命令 | 用途 |
| --- | --- |
| `dataset-desc`、`classes` | 查看当前域及可用对象类 |
| `schema <class> ...`、`relationships <class> ...` | 查看技术属性、字段说明，以及关系名称、两端与描述；关系的 `type/linkTable*` 从 `ontoplato-model-builder` 的 `get-ontomap` 核对 |
| `distinct-values <class> <attribute> [--like <pattern>] [--limit <n>]` | 在当前用户权限下查询单属性去重值 |
| `execute-dsl <json or @file>` | 在当前用户权限下按 `ontoplato-query` DSL 规范查询实时数据 |
| `function list/get/save/delete` | 管理 Function 定义（`OPERATION_READ` / `OPERATION_WRITE`） |
| `metric-view find/get/generate/save/publish/delete` | 发现、沙箱校验（`generate [--save]`）、保存、发布（首次发布可选 `--access self\|domain\|policy:<policyId>`，默认 `self`）与删除 MetricView |
| `action context` / `action find/get/save/trial/publish/delete/re-explain` | 查看 Python 协议与 helper、保存草稿、沙箱试跑、发布与重解 Action |
| `metric-view execute <id> [<params>] [--binding <id>]` | 执行指标视图读取数据 |
| `action execute <id> [<params>] [--file <path> ...]` | 在授权范围内执行业务写动作（文件走 multipart，向量参数用 `{className, attrName, text, fileId, uploadFile}`） |

优先复用已有指标与动作。动作、指标视图与函数怎样编写、试跑和发布，以 `ontoplato-capability-builder` 技能为准（含函数包格式与完整样例）；上表是本技能脚本提供的对应命令。

`relationships` 只供应用发现关系标识与两端，不写入 ontomap，也不返回 `fk`、`n:n`、`graph` 的物理实现。需要核对或修改关系存储格式时使用 `ontoplato-model-builder`。

动作要绑定进面板，执行权须授给使用该面板的角色：`panel type` 只列出调用者有执行权的动作，未列出的动作在 `panel check` 报 `not declared in the type table`。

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


## 预览写保护

应用与面板预览（以及预览中打开的对话和委派智能体）按当前用户权限读取实时数据，但**禁止任何正式业务写入**，违者返回 `PREVIEW_WRITE_FORBIDDEN`（禁止执行 Action、立即触发器、发起/推进流程或写正式对象/向量；定义保存/发布/删除与工作区文件编辑仍按常规权限放行）。验证动作行为用沙箱试跑（见 `ontoplato-capability-builder`）；真实业务写入在发布后的正式页面以目标用户权限验收。
