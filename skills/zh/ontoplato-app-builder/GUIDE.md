# 应用构建技术指南

本文是 [SKILL.md](SKILL.md) 的应用层技术细节：连接方式、应用级命令、`application.json` 与入口准入、静态资源、预览与发布、智能体委派及预览写保护。命令通过 `node <this-skill>/scripts/ontomato.mjs <command>` 运行（`<this-skill>` 指本技能 `SKILL.md` 所在目录）。面板/投影/组件编写与 `panel check` 见 `ontoplato-panel-builder`。

## 连接与工作区

JSON 参数支持内联 JSON 或 `@file`；可用 `--lang <tag>` 指定响应语言。

- **平台内运行**：宿主自动注入 `ONTOMATO_WORKBENCH_URL`、`ONTOMATO_ONTOLOGY_URL` 及会话凭据，CLI 自动解析当前工作区。直接编辑挂载的 `work/` 目录，不要将其导入自身、不要执行 `git commit`、不要写入凭据。用 `commit_files` 提交（路径相对于 `work/`），规则见 [SKILL.md 预览、提交与发布](SKILL.md#预览提交与发布)。
- **平台外直连**：将 `ONTOMATO_URL` 设为部署根地址（含部署前缀，或配置 `application.yml` 中的 `envUrl`），并设置 `ONTOMATO_TK`（浏览器会话令牌）或 `ONTOMATO_API_KEY`（API Key 优先）。本地预览与发布流程见[检查、预览与发布](references/register-and-open.md)。

工作区即应用源码树。业务定义留在后端，不要复制到工作区充当第二事实源；下载的参考文档与临时文件放在源码树之外。

### 从已登录浏览器接入 CLI

1. 在已登录的 OntoPlato 标签页打开开发者工具：Chromium 中进入 **Application → Local Storage** 选中当前站点并复制 `data_agent_token`（也可在已认证请求的 **Request Headers → tk** 获取）。
2. 在 Bash / Zsh 中设置部署根地址并静默读入令牌后验证：

   ```sh
   export ONTOMATO_URL='https://your-host.example/your-deployment-prefix'
   unset ONTOMATO_API_KEY
   IFS= read -rs ONTOMATO_TK
   export ONTOMATO_TK
   node <this-skill>/scripts/ontomato.mjs panel applications > /dev/null
   ```

若部署无路径前缀则仅填源地址；令牌过期后重新登录再取即可。

## 应用层命令

| 命令 | 说明 |
| --- | --- |
| `sdk icons` | 当前 SDK 可用于应用的图标列表 |
| `panel applications`、`panel uses <applicationId>` | 查看应用导航目录；`panel uses` 只列调用者自己能进入的入口，不能用来核对入口声明（本应用的入口以 `application.json` 为准） |
| `panel preview <working\|commit> [--workspace <id>]` | 读取个人工作区的单面板预览候选 JSON |
| `panel register <dir\|json\|@file> [--material <file>]` | 平台外发布应用目录或登记旧单面板材料 |
| `panel delete application <id>` | 通过属主删除试制应用（删除面板用 `ontoplato-panel-builder`） |
| `workspace list\|create\|get\|tree\|commits\|sessions\|content\|diff\|rename\|delete\|import\|restore` | 平台外管理个人工作区与提交历史 |
| `agent <command>` | 委派智能体（沿用当前运行权限与预览写保护） |

## 应用源码结构

平台项目与本地开发共用同一套目录结构：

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

其中 `panels/` 与 `projections/` 的文件契约及编写方法见 `ontoplato-panel-builder`。应用定义与入口由 `application.json` 管理：

- `application.json` 存放完整应用定义：`declaration` 含多语言 `names`/`descriptions`、`icon`（从 `sdk icons` 选取，如 `"app-window"`；`"chat"` 与 `"settings"` 仅限平台内置）与 `groups`；`entry` 仅含 `path` 与 `renderer: "panels"`（**严禁写 `entry.home` 或 `entryKey`**，由平台派生）；保留 `panelUses` 及存在的 `allowStandalone`、`framePanelId`、`theme`、`delivery`。其中 `delivery.packages` 为字符串数组，记录目录返回的包引用（平台共享包如 `"charts"`，本域组件包如 `"domain-package:charts"`）。
- 跨域导入的应用包草稿会把域内相对组件与域包引用保留为未绑定占位符 `unconfirmed:<原引用>`（即使目标域存在同名且接线相同的条目也不会自动绑定），`IMPORT.md` 列出使用位置、来源、目标域候选与操作提示。**删除 `IMPORT.md` 不会跳过确认**；需在目标域通过 `ontoplato-panel-builder` 的 `component list` 选定实际条目并替换草稿中的 `unconfirmed:` 引用后，预览与发布服务端复核才会放行。
- 每个入口（`panelUse`）含稳定 `id`、域内唯一 `pageKey`、`panelId`、`path` 与多语言 `names`（必填，菜单、页面目录和权限策略都用它显示）；可按需配 `inputs`（给面板 `external: true` 状态接线，含跳往同级入口的地址）与 `defaultAgent`（覆盖默认智能助手，写 `{"kind":"id","id":"<agentId>"}` 或 `{"kind":"preset","agentKind":"<kind>"}`）。
- **进不进菜单和谁能进是两回事。** `inMenu: false` 只让入口不出现在应用菜单，用于详情页这类要带对象、从别的页面跳进来的入口；它照常按地址打开、照常判准入。作者和共同作者总能进自己应用的全部入口；对其他人，谁能进只看权限策略里对该入口的授权，进菜单或域管理员都不会因此放行。
- **`initialOpenEntryIds` 只在首次发布（创建应用）时生效，且只决定作者和共同作者以外的人**：所列入口向本域全体成员开放；登记人无权授予的依赖对象不会授予，回执写明实际给了什么与没给什么，之后由管理员在权限策略「入口」页签查看缺口并补上。其他用户要能进的入口都要列入，包括 `inMenu: false` 的详情页；空数组表示仅作者与共同作者可进、不对他人开放。应用创建后再发布会忽略该字段，之后新增的入口由管理员在权限策略里授权。

### 应用静态资源

本应用自有的图片或视频直接放在源码根目录 `assets/` 下（无需另写清单）。当前支持 PNG、JPEG、WebP、GIF 与 WebM（SVG 保持内联），单文件上限 8 MiB、应用源码总量上限 20 MiB。在静态 HTML（`src`、`poster`、`srcset`）或 CSS `url(...)` 中一律以字面量 `app-asset:assets/<path>` 引用，不支持在脚本中动态拼接。其他应用复用该面板时必须同时提供同名 `assets/<path>` 文件。

## 预览与发布

发布前先通过 `ontoplato-panel-builder` 运行 `panel check <应用根目录>` 做到零报错。

在应用构建器中预览候选版本，经用户同意后通过页面已登记的**发布（Publish）**操作上线（默认在对话里确认，全自动会话免确认）；若平台报告存在漂移（drift），先执行**同步（Sync）**并在源码中解决冲突后再发布。发布后打开已声明入口验收实际页面。

- **平台内运行**：发布只包含已提交的内容，未提交的改动不会被发布；发布表单不选提交即发布最新一次提交。
- **平台外运行**：`panel check` 零报错后运行 `panel register <应用目录>`，源码作为该应用的应用构建器项目的新提交按同一规则发布，见[检查、预览与发布](references/register-and-open.md)。

兼容旧单面板根目录（`panel.json` + `panel.html` + `registration.json`）的约束见[检查、预览与发布](references/register-and-open.md)。

## 智能体委派

在平台对话中，使用原生 `agent` 工具或 `node <this-skill>/scripts/ontomato.mjs agent <command>`，后者沿用当前运行权限并受相同的预览写保护限制。

## 命令输入与失败契约

位置参数（名称、ID、路径等）均为字符串；无方括号为必填，有方括号为可选。JSON 仅解析一次，缺字段或类型错误会直接以属主字段名和错误提示非零退出。

| 命令组 | 参数与默认值规则 |
| --- | --- |
| `sdk icons` | 无参数，返回当前 SDK 允许的应用图标列表。 |
| `panel applications` / `panel uses <id>` | `uses` 必填应用 ID。 |
| `panel preview <working\|commit>` | 平台外必填 `--workspace <id>`；平台内自动解析当前工作区。 |
| `panel register` | 必填应用目录或登记材料 JSON/`@file`；旧单面板模式配 `--material`。 |
| `panel delete application <id>` | 必填应用 ID。 |
| `workspace list/commits/sessions/tree/create/get/rename/delete/content/diff/restore/import` | 除 `list` 外均须传所需 ID/路径/提交信息；不自动臆造缺失 ID 或 commit。 |

## 预览写保护

应用与面板预览（以及预览中打开的对话和委派智能体）按当前用户权限读取实时数据，但**禁止任何正式业务写入**，违者返回 `PREVIEW_WRITE_FORBIDDEN`（禁止执行 Action、立即触发器、发起/推进流程或写正式对象/向量；定义保存/发布/删除与工作区文件编辑仍按常规权限放行）。验证动作行为用沙箱试跑（见 `ontoplato-capability-builder`）；真实业务写入在发布后的正式页面以目标用户权限验收。
