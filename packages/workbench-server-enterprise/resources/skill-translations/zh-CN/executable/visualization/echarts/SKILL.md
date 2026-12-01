## 使用场景

对话里需要一张图，并且这张图还要能加入看板、对象视图或指标组件时使用本技能。它产出可复用的 `.chart.json` 图文件；平台负责绘制，文件指明 MetricView 时按当前参数重新读取该指标。地图使用 leaflet 或 admin-choropleth-map 技能。

## 命令

将输入写入 JSON 文件，再执行：

`node /skills/echarts/scripts/index.mjs work/input.json`

用 Markdown 图片引用命令打印的 `outputs/<name>.chart.json` 路径。图片说明就是对话里的图标题，加入看板时成为卡名。图文件本身不写标题。外部环境使用实际安装路径。

数据行必须已是最终粒度：计数、占比等业务计算属于 MetricView 的输出；技能只选择列、排序并按显示设置限量。

## 输入

```json
{
  "chartType": "bar",
  "name": "staff-by-department",
  "dataset": "outputs/staff.dataset.json",
  "fields": { "xAxis": "department", "yAxis": "headcount" },
  "display": { "sort": [{ "field": "headcount", "order": "desc" }], "displayLimit": 10 },
  "source": { "metric": { "metricId": "metric-id", "parameters": { "year": 2025 } } }
}
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `chartType` | 是 | 下表中的图型。 |
| `name` | 是 | 输出文件名，不含目录和扩展名。 |
| `data` | 二选一 | 直接写在输入文件里的数据行。 |
| `dataset` | 二选一 | 要读取的数据文件：已接受的数据集文件，或 JSON 行数组/`{ "rows": [...] }`。 |
| `fields` | 是 | 按下表把字段角色映射到真实列名。 |
| `display` | 否 | 下方显示设置。 |
| `seriesNames` | 否 | 系列列名到图例名称。 |
| `axisNames` | 否 | `{ "x": "...", "y": "...", "y2": "..." }` 坐标轴名称。 |
| `graphInput` | 图关系图时必填 | `object` 或 `edges`。 |
| `source` | 否 | MetricView 引用；只接受 `metric` 或 `dataset`，其他键会报错。 |

`dataset` 是命令运行所在工作区目录下的路径；读取后会自动记为这张图的来源。

## 图型和字段角色

角色值必须是列名本身；结尾带 `?` 的角色可选。

| `chartType` | 字段角色 |
| --- | --- |
| `bar`、`line`、`area-line`、`pictorial-bar` | `xAxis`、`yAxis`（一个或多个数值列） |
| `bar-line` | `xAxis`、`barSeries`（一个或多个）、`lineSeries` |
| `pie`、`donut`、`nightingale-rose`、`treemap`、`funnel` | `name`、`value`、`share?` |
| `sankey` | `source`、`target`、`value` |
| `scatter` | `xAxis`、`yAxis`、`name?`、`size?` |
| `heatmap` | `xAxis`、`yAxis`（都为类目）、`value`（数值） |
| `radar` | `name`、`value`（每行一个非负轴） |
| `sunburst` | `id`、`parent`、`name`、`value`、`share?`（根节点的 `parent` 为 null） |
| `boxplot` | `category`、`min`、`q1`、`median`、`q3`、`max` |
| `gauge`、`liquid-fill` | `value`（一行，并为该列给出明确格式） |
| `timeline` | `date`、`name`、`description` |
| `graph` | `graphInput: "object"` 时用 `nodes`、`links`（一行内两个 JSON 数组）；`graphInput: "edges"` 时用 `source`、`target`、`value?`、`relation?`、`sourceName?`、`targetName?`、`sourceCategory?`、`targetCategory?` |

## 显示设置

`display` 支持 `sort`、`displayLimit` 和 `formats`。排序稳定，空值排在最后，数值本身不变。

```json
{
  "sort": [{ "field": "amount", "order": "desc" }],
  "displayLimit": 10,
  "formats": {
    "amount": { "kind": "number", "decimals": 0 },
    "rate": { "kind": "percent", "scale": 100 }
  }
}
```

百分比必须给出 scale：`100` 把 `0.25` 显示为 `25%`，`1` 把 `25` 显示为 `25%`。

## 来源引用

读取 `dataset` 文件时，该文件会自动记为这张图的来源。数据来自一个 MetricView 时，再写：

`"source": { "metric": { "metricId": "...", "parameters": { ... } } }`

id 和参数从已接受数据集的指标 recipe 或 `ontology-query` 的 `metrics` / `execute-metric` 抄录，不要编造；MetricView 引用优先于自动记录的文件。两者都没有时（例如只有内联 `data`），这张图只能在当前对话查看，不能加入看板或带到别处。`source` 只接受 `metric` 或 `dataset`，其他键会报错。

## 修改

修改输入后用同一个 `name` 重新执行命令。图文件就是图本身，直接引用生成的文件，不要手工编辑。命令报告 `MISSING_FIELDS`、映射无效或文件无效时，按提示修正角色或列名后重跑。
