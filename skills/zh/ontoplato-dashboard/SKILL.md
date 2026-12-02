---
name: ontoplato-dashboard
description: 在无实时页面的命令行或后台运行中读取、链接、创建、添加卡片和更新已保存的 OntoPlato 仪表盘。
compatibility: 需要 Node.js 24+。API 命令支持平台注入环境变量（ONTOMATO_WORKBENCH_URL 与 ONTOMATO_TK、ONTOMATO_API_KEY 或 ONTOMATO_EXECUTION_CALLBACK）或外部工作区/技能目录的 application.yml。
---

# 仪表盘管理

本技能适用于**无实时仪表盘页面的命令行或后台运行**（例如定时任务、委派运行或外部 CLI，无法使用 `present` / `fill_form` / `page_action`）。若对话旁已打开实时 `/dashboards` 页面，请改用当前页上下文与 `ontoplato-page-operator` 技能。

从工作区根目录执行 `node <this-skill>/scripts/dashboard-pages.mjs <command> [options]`（`<this-skill>` 指本 `SKILL.md` 所在目录）。API 命令通过共享连接层自动适配认证：优先使用平台注入的 `ONTOMATO_WORKBENCH_URL`（`/api` 之前的工作台基址或后台回调基址）与凭据（`ONTOMATO_EXECUTION_CALLBACK` + `ONTOMATO_RUN_ID`、`ONTOMATO_API_KEY` 或 `ONTOMATO_TK`）；在平台外未设环境变量时，自动读取当前目录或技能目录的 `application.yml`（支持 `envUrl` / `workbenchUrl` 配合 `apiKey`、`tk` 或 `user` + `password` + `domainId` 走 SSO 登录）。

| 命令 | 说明 |
| --- | --- |
| `link --dashboard-id ID [--card-id ID]` | 生成已保存仪表盘或指定卡片（含图表、指标、数据表卡片）的相对 Markdown 链接。 |
| `list` | 列出当前用户的仪表盘。 |
| `read --dashboard-id ID` | 读取仪表盘、分组与已保存卡片 ID。 |
| `card --dashboard-id ID --card-id ID` | 读取卡片保存的查询、图表配置、当前列与数据行、MetricView 描述及截断标记。 |
| `parameters --dashboard-id ID --card-id ID` | 读取参数字段、当前值、只读键及版本号。 |
| `create --name NAME` | 新建空仪表盘（初始 `groups: []`）并输出 `data.id` 与 `data.name`。 |
| `add-chart-file (--form work/card.json \| --artifact-id UUID [--session-id UUID] [--run-id UUID] (--dashboard-id ID --group-id ID \| --name NAME) [--title TEXT])` | 将平台已保存的 `.chart.json` 产物加入指定仪表盘分组，或直接新建仪表盘并添加首张图表卡片。 |
| `add-dataset (--form work/card.json \| --dataset-artifact-id UUID --dashboard-id ID --group-id ID [--session-id UUID] [--name TEXT])` | 将平台对话中已交付的正式 `.dataset.json` 产物沉淀为数据表卡片并加入指定分组。 |
| `create-from-dataset (--form work/card.json \| --dataset-artifact-id UUID [--session-id UUID] [--name TEXT])` | 直接由平台对话中已交付的正式 `.dataset.json` 产物新建仪表盘及首张数据表卡片。 |
| `save --operation OP --form work/form.json` | 校验并直接调用仪表盘保存接口更新布局、分组、名称或参数。 |

## 向仪表盘添加卡片与平台内外边界

`save --operation dashboard.layout` 只允许调整已保存的分组与卡片布局，不能直接把新图表或新查询塞进空仪表盘。添加首张或新增卡片时，按来源与运行场景选择对应命令：

- **新建带首张卡片的仪表盘（推荐一步完成）**：
  - 图表卡片：`add-chart-file --artifact-id <uuid> [--session-id <uuid> --run-id <uuid>] --name "仪表盘名" [--title "卡片标题"]`（自动建组并落卡）；
  - 数据表卡片：`create-from-dataset --dataset-artifact-id <uuid> [--session-id <uuid>] [--name "仪表盘名"]`。
- **向已有空仪表盘加卡**：`create --name "..."` 创建的空仪表盘初始没有分组；先用 `save --operation dashboard.layout` 新增至少一个空分组（`{id, groups:[{id:"<uuid>", title:"分组名", charts:[], metrics:[]}]}`），再用该 `groupId` 调用 `add-chart-file` 或 `add-dataset`。
- **平台内外能力边界**：
  - **`add-chart-file`**（`POST /api/dashboards/add-chart-file`）：平台内与平台外均可调用。平台内缺省 `--session-id` / `--run-id` 时自动读取 `ONTOMATO_SESSION_ID` / `ONTOMATO_RUN_ID`；**平台外使用时必须显式提供当前用户在平台已有对话中生成的 `{sessionId, runId, artifactId}`**，接口校验产物归属及 `.chart.json` 合法性，不支持直接上传本地孤立的 `.chart.json` 文件。
  - **`add-dataset` 与 `create-from-dataset`**（`POST /api/dashboards/add-dataset`、`POST /api/dashboards/create-from-dataset`）：**依赖平台对话内产生的正式可沉淀数据集产物（`sessionId` + `datasetArtifactId`），主要面向平台内对话使用**；平台外仅在已持有该用户在平台对话中留存的 `sessionId` 与 `datasetArtifactId` 时可调用，无法直接上传本地数据集文件。

本技能脚本对外依赖以下工作台仪表盘接口（基址 `<workbenchUrl>/api/dashboards`）：

| 命令 | 依赖接口 |
| --- | --- |
| `list` / `read` | `GET /api/dashboards`、`GET /api/dashboards/:id` |
| `card` / `parameters` | `POST /api/dashboards/query-card`、`POST /api/dashboards/card-parameter-form` |
| `create` | `POST /api/dashboards/create` |
| `add-chart-file` | `POST /api/dashboards/add-chart-file` |
| `add-dataset` / `create-from-dataset` | `POST /api/dashboards/add-dataset`、`POST /api/dashboards/create-from-dataset` |
| `save` | `POST /api/dashboards/modifyLayout`、`/modify`、`/modifyResultSetName`、`/modifyMetricName`、`/modifyDimensionName`、`/save-card-parameters` |

## 在回复中链接仪表盘

先用 `list` 查找目标仪表盘，如需定位到卡片再用 `read` 取得卡片 ID，然后用已保存的真实 ID 运行 `link`（不要凭显示名猜测 ID）。`link` 输出平台内相对哈希链接（`[...](#/dashboards?...)`），在平台回复中直接粘贴并保持目标地址不变（可按回复语言调整链接文字）；切勿自行用 `ONTOMATO_*_URL` 拼地址，也不要把链接放进代码块。在平台外终端如需浏览器打开链接，由调用方自行在哈希前补上浏览器访问基址 `<envUrl>/`。

## 解读已保存卡片结果

读取 `card` 与 `parameters`，依据返回的真实列、数据行与显式格式说明解读，保留空值与真实零值；不可用的结果不是零。解释可见图表时，将显示排序/限量与 MetricView 截断区分开；存在截断时仅陈述已返回范围内的数据。总计、占比、单位和业务计算归属 MetricView，不得凭图表自行估算。

`card` 返回的 `file.name` 指向已保存卡片内部的图件，不在当前会话工作区中，切勿在回答中嵌入、引用或拼接 `outputs/` 路径。要展示图表时，链接该已保存卡片，或使用 `ontoplato-chart` 技能在当前工作区生成对话图表并引用其输出路径。

## 后台更新仪表盘

将请求体写入 `work/form.json` 后执行 `save --operation <OP> --form work/form.json`：

| 操作（`OP`） | 请求体结构 |
| --- | --- |
| `dashboard.layout` | `{id,groups}`。保留所有需保留的分组与卡片 ID，卡片补丁中不要传 `query`/`source`；图表卡片补丁含 `id` 及可选 `name`/`layout`/`chartFile`。 |
| `dashboard.rename` | `{id,name}` |
| `dashboard.chart.rename` | `{id,chartId,resultSetName}` |
| `dashboard.metric.rename` | `{id,metricId,metricName}` |
| `dashboard.group.rename` | `{id,groupId,dimensionName}` |
| `dashboard.card.parameters` | `{dashboardId,cardId,revision,values}`。传入参数表单当前 `revision` 与仅含改动项的文本值，保留只读字段。 |

其中 `chartId` 与 `metricId` 是 `read` 返回的已保存图表/指标卡片 ID（不是 `query.metricId`），`groupId` 是已保存的分组 ID。

## 更新卡片图表绘制

调整图表样式时，先读取仪表盘与卡片当前数据，用 `ontoplato-chart` 技能生成图表文件；在后台 `dashboard.layout` 中写入卡片的 `chartFile: {name,content}` 前，先将副本转为入库态（清空指标数据行并去掉 `ontomato.metric` 与 `ontomato.dataset`），同时保留其他卡片与既有查询。业务口径或数据源变更归属 MetricView。
