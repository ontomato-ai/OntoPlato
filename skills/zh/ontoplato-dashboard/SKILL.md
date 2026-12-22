---
name: ontoplato-dashboard
description: 管理 OntoPlato 仪表盘与卡片：查看和链接已有仪表盘、解读已保存卡片数据、新建仪表盘、把已落盘的图表或数据集加为卡片，以及调整分组、名称、布局、图表样式和查询参数。仅画单张图见 ontoplato-chart，撰写分析报告见 ontoplato-report，在实时页面预览未保存草稿或执行页面确认删除见 ontoplato-page-operator。
compatibility: 需要 Node.js 24+。API 命令支持平台注入环境变量（ONTOMATO_WORKBENCH_URL 与 ONTOMATO_TK、ONTOMATO_API_KEY 或 ONTOMATO_EXECUTION_CALLBACK）或外部工作区/技能目录的 application.yml。
---

# 仪表盘管理

本技能用于查看、链接、解读、创建和更新用户已保存的 OntoPlato 仪表盘与卡片。

## 边界、直办原则与分工

- **意图明确且有权限就直接办**：平台内对话、定时/后台任务和外部 CLI 均可直接调用本技能的正式命令办理并核对结果，无需为了走流程再打开 `/dashboards` 页面、填表等人点击提交；没有打开页面不是拒绝办理的理由。
- **何时改用或配合 `ontoplato-page-operator`**：仅当用户正在看已打开的 `/dashboards` 页面并要检查或调整页面上未保存的草稿预览、需要用 `present` 在侧边栏打开并定位某仪表盘/卡片，或需要执行当前命令行未提供的页面操作（例如经平台确认弹窗删除整个仪表盘）时，使用 `ontoplato-page-operator`。
- **只做到用户要求的那一步**：问现状或解读卡片只读不改；改名、调布局、换样式或改参数只动指定对象，保留其余分组与卡片。遇到权限拒绝、目标不存在或缺少必需的平台产物 ID 时停止写入，如实说明卡在哪一步，不编造 ID、不绕过权限。
- **相邻技能分工**：只画单张对话图用 `ontoplato-chart`；撰写分析报告或导出 PPT 用 `ontoplato-report`；修改统计口径或数据源归属 MetricView，不在仪表盘卡片里硬改或估算。

## 命令入口与连接方式

从工作区根目录执行 `node <this-skill>/scripts/dashboard-pages.mjs <command> [options]`（`<this-skill>` 指本 `SKILL.md` 所在目录）。脚本通过共享连接层自动适配认证：优先使用平台注入的 `ONTOMATO_WORKBENCH_URL` 与凭据（`ONTOMATO_EXECUTION_CALLBACK` + `ONTOMATO_RUN_ID`、`ONTOMATO_API_KEY` 或 `ONTOMATO_TK`）；平台外未设环境变量时，自动读取当前目录或技能目录的 `application.yml`（支持 `envUrl` / `workbenchUrl` 配合 `apiKey`、`tk` 或 `user` + `password` + `domainId` 走 SSO 登录）。切勿向用户索要或打印凭据。

| 命令 | 用途 |
| --- | --- |
| `list` | 列出当前用户的仪表盘。 |
| `read --dashboard-id ID` | 读取仪表盘、分组与已保存卡片 ID。 |
| `link --dashboard-id ID [--card-id ID]` | 生成已保存仪表盘或指定卡片（图表、指标、数据表卡片）的相对 Markdown 链接。 |
| `card --dashboard-id ID --card-id ID` | 读取卡片保存的查询、图表配置、当前列与数据行、MetricView 描述及截断标记。 |
| `parameters --dashboard-id ID --card-id ID` | 读取卡片参数字段、当前值、只读键及版本号（`revision`）。 |
| `create --name NAME` | 新建空仪表盘（初始 `groups: []`）并输出 `data.id` 与 `data.name`。 |
| `create-group --dashboard-id ID --name NAME` | 在已有仪表盘加一个空分组。服务端创建分组 ID。 |
| `restyle-chart --dashboard-id ID --card-id ID --chart-file outputs/new.chart.json` | 仅替换已有图表卡的绘制方式，保留查询和其余卡片。 |
| `add-chart-file (--form work/card.json \| --artifact-id UUID [--session-id UUID] [--run-id UUID] (--dashboard-id ID --group-id ID \| --name NAME) [--title TEXT])` | 将平台已留存的 `.chart.json` 产物加入指定分组，或一步新建仪表盘并添加首张图表卡片。 |
| `add-dataset (--form work/card.json \| --dataset-artifact-id UUID --dashboard-id ID --group-id ID [--session-id UUID] [--name TEXT])` | 将平台对话中已交付的正式 `.dataset.json` 产物沉淀为数据表卡片并加入指定分组。 |
| `create-from-dataset (--form work/card.json \| --dataset-artifact-id UUID [--session-id UUID] [--name TEXT])` | 直接由平台对话中已交付的正式 `.dataset.json` 产物新建仪表盘及首张数据表卡片。 |
| `save --operation OP --form <work/form.json\|@file\|json>` | 校验并提交仪表盘布局、分组、名称或卡片参数更新。 |

## 新建仪表盘与添加卡片

用 `dashboard.layout` 编排分组与已有卡片。添加新卡片时按来源选命令。

- **一步新建带首张卡片的仪表盘（推荐）**：
  - 图表卡片：`add-chart-file --artifact-id <uuid> [--session-id <uuid> --run-id <uuid>] --name "仪表盘名" [--title "卡片标题"]`（自动建组并落卡）；
  - 数据表卡片：`create-from-dataset --dataset-artifact-id <uuid> [--session-id <uuid>] [--name "仪表盘名"]`。
- **向空仪表盘加卡**。已有目标组时直接用它。若 `groups: []`，用 `create-group --dashboard-id ID --name "分组名"` 建组，随后用 `read` 取得分组 ID，交给 `add-chart-file` 或 `add-dataset`。
- **平台产物 ID 边界**：
  - `add-chart-file` 平台内外均可调用。平台内省略 `--session-id` / `--run-id` 时自动读取 `ONTOMATO_SESSION_ID` / `ONTOMATO_RUN_ID`；平台外必须显式提供同一用户在平台已有对话中留存的 `{sessionId, runId, artifactId}`。接口会校验产物归属与 `.chart.json` 合法性，不支持直接上传本地孤立 `.chart.json` 文件。
  - `add-dataset` 与 `create-from-dataset` 依赖平台对话产出的正式可沉淀 `.dataset.json` 产物（`sessionId` + `datasetArtifactId`），不支持直接上传本地数据集文件。
  - 若当前上下文没有对应的产物 UUID，如实说明无法直接通过脚本落卡（不要编造 UUID），用户可在对话中直接点击图表/数据集卡片上的加入仪表盘入口完成沉淀。

## 链接仪表盘与解读已保存卡片

- **链接到已保存的卡片**。优先原样使用 `restyle-chart` 保存回执中的 `link`。其他场景按需用 `link` 命令生成。平台内保留完整的 `#/dashboards?...` 目标地址，只翻译链接文字，不添加域名或占位前缀。在外部浏览器打开时由调用方提供实际平台地址。
- **解读卡片数据**：同时读取 `card` 与 `parameters`，依据返回的真实列、数据行、显式格式说明、生效参数与截断标记解读。保留空值与真实零值（不可用结果不是零）；区分图表显示排序/限量与 MetricView 截断，存在截断时仅陈述已返回范围内的数据；总计、占比、单位和业务计算归属 MetricView，不得凭图自行估算。
- **禁止错误引用内部图件路径**：`card` 返回的 `file.name` 指向已保存卡片内部的图件，不在当前会话工作区中，切勿在回复中嵌入、引用或拼接 `outputs/` 路径。需要展示图表时，链接该已保存卡片，或使用 `ontoplato-chart` 在当前工作区生成对话图表并引用其输出路径。

## 更新布局、名称、参数与图表绘制

将请求体写入 `work/form.json`（或直接传 JSON）并执行 `save --operation <OP> --form work/form.json`：

| 操作（`OP`） | 请求体结构 |
| --- | --- |
| `dashboard.layout` | `{id, groups}`。必须保留所有要留下的分组与卡片 ID，卡片补丁不要传 `query`/`source`；图表卡补丁含 `id` 及可选 `name`/`layout`/`chartFile`，指标卡与数据表卡补丁含 `id` 及可选展示字段（数据表卡改名通过 `tables` 补丁传 `{id, name}`）。 |
| `dashboard.rename` | `{id, name}` |
| `dashboard.chart.rename` | `{id, chartId, resultSetName}` |
| `dashboard.metric.rename` | `{id, metricId, metricName}` |
| `dashboard.group.rename` | `{id, groupId, dimensionName}` |
| `dashboard.card.parameters` | `{dashboardId, cardId, revision, values}`。先调 `parameters` 取当前 `revision` 与可写字段，仅传改动项的文本值，保留只读字段。 |

其中 `chartId`、`metricId` 是 `read` 返回的已保存卡片 ID（不是 `query.metricId`），`groupId` 是已保存的分组 ID。

**只改一张图的样式**。用 `card` 取当前数据，按 `ontoplato-chart` 生成新图后执行 `restyle-chart`。脚本读取现有布局，将图表转换为只含绘制配置的副本，保留原卡查询和整盘卡片。新图的数据快照和来源不会替换卡片的数据源。

## 核对与汇报

写操作以命令成功回执为准，必要时用 `read` 或 `card` 回读确认；脚本校验失败或服务端拒绝时立即停止后续写入。向用户汇报时用日常用语说明查看或修改了哪张仪表盘与卡片、生效范围、存在的截断或未完成项，并附上 `link` 生成的链接；除非用户询问，省去接口路径、内部操作名和原始 UUID。
