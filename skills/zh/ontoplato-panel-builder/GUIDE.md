# 面板构建技术指南

本文是 [SKILL.md](SKILL.md) 的技术细节：连接方式、命令、自定义域组件、`panels/` 与 `projections/` 文件契约及校验规则。命令通过 `node <this-skill>/scripts/ontomato.mjs <command>` 运行（`<this-skill>` 指本技能 `SKILL.md` 所在目录）。`application.json`、入口准入、工作区提交与发布流程见 `ontoplato-app-builder`。

## 连接方式

JSON 参数支持内联 JSON 或 `@file`；可用 `--lang <tag>` 指定响应语言。

- **平台内运行**：宿主自动注入 `ONTOMATO_WORKBENCH_URL` 及会话凭据，直接对挂载的 `work/` 目录运行 `panel check` 等命令。
- **平台外直连**：将 `ONTOMATO_URL` 设为部署根地址（含部署前缀，或配置 `application.yml` 中的 `envUrl`），并设置 `ONTOMATO_TK`（浏览器会话令牌）或 `ONTOMATO_API_KEY`（API Key 优先）。

从已登录浏览器获取 `ONTOMATO_TK` 后可快速验证连接：

```sh
export ONTOMATO_URL='https://your-host.example/your-deployment-prefix'
unset ONTOMATO_API_KEY
IFS= read -rs ONTOMATO_TK
export ONTOMATO_TK
node <this-skill>/scripts/ontomato.mjs panel type --all > /dev/null
```

## 命令

| 命令 | 说明 |
| --- | --- |
| `sdk current` | 查看当前 SDK 发行信息（版本号、摘要与路径） |
| `sdk read docs/components.md` | 面板可用组件分组概览（每个组件一行） |
| `sdk read docs/components/<Name>.md` | 单个组件完整说明（数据端口、配置、展开类型、输出、插槽、事件与本版公开样式部件） |
| `sdk read docs/components/ui-primitives.md`、`docs/components/theme-tokens.md` | `<sdk-*>` 界面件、`v-sdk-*` 指令与 `--sdk-*` 主题变量 |
| `sdk read components.json` | 当前 SDK 的机器可读组件、界面件与主题变量目录 |
| `sdk icons`、`sdk package <name>` | 列出可用图标，或只读查看组件包信息 |
| `component list [--search <text>] [--offset <n>] [--limit <n>]` | 查询当前域有权使用的统一组件目录（覆盖官方 SDK、平台共享包、本域组件包与本域单件，返回完整 `componentId`、来源、分组、含义与端口声明） |
| `component read <id>` | 读取当前域已登记的单个自定义组件及其当前修订号 |
| `component register <dir> [--revision <n>]` | 从 `component.json`、`component.html` 与可选 `component.mjs` 登记或更新域单件组件（首次登记可设 `publicationAccess`，默认 `{"kind":"self"}`） |
| `panel type <type-id> [--read <name>]` | 查看对象类型读法、参数、`resultSchema` 与操作；`panel type --all` 导出完整类型表供离线校验 |
| `panel projections [--q <text>] [--component <id>] [--object-type <typeId>] [--scope all\|mine\|shared] [--sort updated\|name] [--limit <n>] [--cursor <token>]` | 先全量过滤再分页检索已授权投影 |
| `panel projection <id>`、`panel get <id>` | 读取已授权投影或面板定义（含当前修订号） |
| `panel delete panel <id>` | 通过属主删除面板（删除应用用 `ontoplato-app-builder`） |
| `panel scaffold <type> <dir> [--id <app-id>] [--operation <id>] [--batch <id>]` | 按类型表生成目录页 + 详情页脚手架（`initialOpenEntryIds` 已列入两个入口）；只为带 `form.save` 的平台类型生成编辑/新建表单，客户类只生成只读页 |
| `panel check <dir> [--sdk-dir <release-dir>] [--component-package <dir>]... [--domain-component-package <dir>]... [--type-table <file>]` | 校验面板与绑定；带 `--sdk-dir` 时离线校验并把未提供的依赖列为 `unchecked`（不视作通过）；内置面板用 `--builtin --sdk-dir <release-dir>` |

动作要绑定进面板，执行权须授给使用该面板的角色：`panel type` 只列出调用者有执行权的动作，未列出的动作在 `panel check` 报 `not declared in the type table`。

## 组件来源与自定义域组件

可用组件来自四个统一来源，全部通过 `component list` 查询并原样复制返回的完整 `componentId`（不手写来源前缀、域号、版本或摘要）：
- **平台 SDK**（`source: "sdk"`）：`@ontomato/sdk:<Name>`；
- **平台共享组件包**（`source: "platform-package"`）：`<pkg>:<Member>`（如 `charts:Pie`）；
- **本域组件包**（`source: "domain-package"`）：`domain-package:<pkg>:<Member>`（如 `domain-package:charts:Pie`），同名平台包与本域包可同页并存；
- **本域单件组件**（`source: "domain-component"`）：`domain-component:<uuid>`。

带 `data` 声明的组件一律通过 `projections/<id>.json` 的 `componentId` 建投影并经 `<projection slot="…">` 放置；无 `data` 的纯展示成员（本域单件组件或已安装平台包/本域包的纯展示成员，如 `charts:StatusPill`、`domain-package:charts:StatusPill`）可在 `panel.json` 的 `manifest.components` 中声明局部标签名并在插槽中直接使用，但不得借此绕过投影读写业务数据。使用平台包或本域包时，在 `application.json` 的 `delivery.packages` 列出对应 `packageRef`（如 `["charts", "domain-package:charts"]`）。

仅在官方组件、已安装包、样式复写、`config` 与插槽均无法满足时，通过 `node <this-skill>/scripts/ontomato.mjs component register <directory>` 登记单个域组件（自动写入 `domain-component:<uuid>`），在 `panel.json` 的 `manifest.components` 声明并放入官方组件插槽（完整示例见[列表插槽与行操作](references/panel-authoring/recipes/list-slots-and-row-operations.md)）。首次登记可在 `component.json` 设置 `publicationAccess`（默认 `{"kind":"self"}`，可选 `{"kind":"domain"}`，具备「权限与策略管理·更改」时另可选 `{"kind":"policy","policyId":"..."}`），带 `--revision <n>` 更新时省略。整包安装的组件只能整包覆盖更新，不支持拆包单件修改。

`component.json` 核心契约（无顶层 `description`，无 `declaration.visibility`）：
- 顶层含 `name`、可选 `publicationAccess`（仅创建生效，默认 `{"kind":"self"}`）与 `declaration`；HTML/JS 由同目录 `component.html` 与可选 `component.mjs` 读取。
- `declaration` 必填 `role`（`"presentation" | "input" | "action"`）、`meaning` 与 `ports`（`{ "props": [], "events": [], "slots": [] }`），可选 `group`（用途分组：内置九组或自定义组名原文）；创建时分配 `componentId`，更新时必填。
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

## 面板与投影源码文件

在应用源码树中，面板与投影分别放在 `panels/` 与 `projections/` 下（可从[页面模板](references/templates/README.md)或 `panel scaffold` 起步）：

- `panels/<panelId>/panel.json` 在应用目录树中必须包含 `name`、`description`、`visibility`（`"private"` 或 `"domain"`，禁止 `publicationAccess`）与 `manifest`（可选 `template`、`theme`、`content.messages`）；`manifest.members` 通过 `target: { projectionId: "…" }` 放置正式投影或按 ID 引用面板（简写内联成员仅用于平台内置面板与旧单面板登记材料）。同目录放 `panel.html` 及可选 `panel.mjs`、`panel.css`、`recipes.md`。
- `projections/<projectionId>.json` 存放本应用自有投影的完整定义；跨应用复用时在消费方仅引用已登记的面板 ID 或投影 ID，不复制源码。同一个域内面板 ID 和投影 ID 共用一个 ID 空间，面板和投影不能同 ID。
- 静态图片/视频在 HTML（`src`、`poster`、`srcset`）或 CSS `url(...)` 中以字面量 `app-asset:assets/<path>` 引用，具体静态资源大小限制与存放位置见 `ontoplato-app-builder` 的 `GUIDE.md`。

## 校验与命令失败契约

运行 `panel check <应用根目录>` 校验源码、声明、样式与绑定。组件页与 `components.json` 中的驼峰 `config` 键与 `panel check` 完全同源，若报未公开键请按报错里的 `documented config keys` 修正。内置面板校验见[平台页面改造](references/platform-development.md#检查内置面板)。

位置参数（名称、ID、路径等）均为字符串；无方括号为必填，有方括号为可选。JSON 仅解析一次，缺字段或类型错误会直接以属主字段名和错误提示非零退出。

| 命令组 | 参数与默认值规则 |
| --- | --- |
| `sdk current/icons/package/read` | `read` 必填相对于当前 SDK 发行目录的文件路径；`package` 必填包名。 |
| `component list/read/register` | `list` 支持 `--search`/`--offset`/`--limit`；`read` 必填 `domain-component:<uuid>`；`register` 必填目录，更新带 `--revision <n>`。 |
| `panel type` | 必填 `<type-id>` 或 `--all`。 |
| `panel check` | 必填目录；旧单面板模式配 `--material`；离线校验配 `--sdk-dir`（及可选 `--type-table` / `--component-package` / `--domain-component-package`）。 |
| `panel scaffold` | 必填 `<type>` 与 `<new-dir>`。 |
| `panel delete panel <id>` | 必填面板 ID。 |
