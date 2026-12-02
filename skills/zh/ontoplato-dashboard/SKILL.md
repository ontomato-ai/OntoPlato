---
name: ontoplato-dashboard
description: 在无实时页面的命令行或后台运行中读取、链接、创建和更新已保存的 OntoPlato 仪表盘。
compatibility: 需要 Node.js 24+。API 命令使用 ONTOMATO_WORKBENCH_URL 与 ONTOMATO_TK、ONTOMATO_API_KEY 或 ONTOMATO_EXECUTION_CALLBACK。
---

# 仪表盘管理

本技能适用于**无实时仪表盘页面的命令行或后台运行**（例如定时任务或委派运行，无法使用 `present` / `fill_form` / `page_action`）。若对话旁已打开实时 `/dashboards` 页面，请改用当前页上下文与 `ontoplato-page-operator` 技能。

从工作区根目录执行 `node <this-skill>/scripts/dashboard-pages.mjs <command> [options]`（`<this-skill>` 指本 `SKILL.md` 所在目录）。API 命令自动适配连接：使用 `ONTOMATO_WORKBENCH_URL`（`/api` 之前的工作台基址或后台回调基址），配合用户凭据（`ONTOMATO_TK` 或 `ONTOMATO_API_KEY`）或默认执行者回调凭据（`ONTOMATO_EXECUTION_CALLBACK` + `ONTOMATO_RUN_ID`），以及可选的 `ONTOMATO_LANGUAGE`。

| 命令 | 说明 |
| --- | --- |
| `link --dashboard-id ID [--card-id ID]` | 生成已保存仪表盘或指定卡片的 Markdown 链接；传入卡片 ID 时同时选中该卡片。 |
| `list` | 列出当前用户的仪表盘。 |
| `read --dashboard-id ID` | 读取仪表盘、分组与已保存卡片 ID。 |
| `card --dashboard-id ID --card-id ID` | 读取卡片保存的查询、图表配置、当前列与数据行、MetricView 描述及截断标记。 |
| `parameters --dashboard-id ID --card-id ID` | 读取参数字段、当前值、只读键及版本号。 |
| `create --name NAME` | 新建空仪表盘并输出 `data.id` 与 `data.name`，供后续 `read`/`link`/`save` 使用。 |
| `save --operation OP --form work/form.json` | 校验并直接调用仪表盘保存接口更新布局、名称或参数。 |

## 在回复中链接仪表盘

先用 `list` 查找目标仪表盘，如需定位到卡片再用 `read` 取得卡片 ID，然后用已保存的真实 ID 运行 `link`（不要凭显示名猜测 ID）。在回复中直接粘贴 `link` 输出的 Markdown 链接并保持目标地址不变（可按回复语言调整链接文字）；切勿自行用 `ONTOMATO_*_URL` 拼地址，也不要把链接放进代码块。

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
