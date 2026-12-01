---
name: ontoplato-chart
description: 从查询结果或数据集生成并修订可复用的 .chart.json 图表与地图文件，覆盖常规图表（柱状、折线、饼图、树图、漏斗、桑基、散点、热力、雷达、旭日、箱线、仪表盘、时间线、关系图）、WGS-84 点位地图与中国省级设色地图。
compatibility: 需要 Node.js 24 或更高版本。
---

# 图表制作

## 使用场景

当对话需要一张可进入看板、对象视图或指标组件的图表或地图时使用本技能。它产出可复用的 `.chart.json` 文件；平台负责绘制，文件指明 MetricView 时按当前参数重新读取该指标。本技能统一覆盖常规统计图表、WGS-84 点位图（`leaflet-map`）与中国省级设色图（`admin-choropleth-map`）。

## 命令

从工作区根目录将输入写入 JSON 文件并执行（`<this-skill>` 指本 `SKILL.md` 所在目录）：

```sh
node <this-skill>/scripts/index.mjs work/input.json
```

用 Markdown 图片引用命令输出的 `outputs/<name>.chart.json` 路径。图片说明就是对话中显示的图标题，加入看板时成为卡片名称；不要把标题写进图文件。

数据行必须已是最终粒度：计数、占比等业务计算归属 MetricView 或取数逻辑；本技能只做选列、排序与显示限量。

## 输入结构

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
| `chartType` | 是 | 下表中的图型（含 `leaflet-map` 与 `admin-choropleth-map`）。 |
| `name` | 是 | 输出文件名，不含目录和扩展名。 |
| `data` | 二选一 | 直接写在输入文件里的数据行数组。 |
| `dataset` | 二选一 | 工作区中的数据文件路径：已接受的 `.dataset.json`，或 JSON 行数组/`{ "rows": [...] }`。 |
| `fields` | 是 | 按下表把字段角色映射到真实列名。 |
| `display` | 否 | 显示设置（`sort`、`displayLimit`、`formats`）。 |
| `seriesNames` | 否 | 系列列名到图例名称映射。 |
| `axisNames` | 否 | `{ "x": "...", "y": "...", "y2": "..." }` 坐标轴名称。 |
| `graphInput` | 关系图必填 | `object` 或 `edges`。 |
| `featureNameProperty` | 省级设色图可选 | `admin-choropleth-map` 匹配的边界属性：省略为简称，`fullname` 为全称，`code` 为行政区代码。 |
| `source` | 否 | 来源引用；只接受 `metric` 或 `dataset`，其他键会被拒绝。 |

## 图型与字段角色

角色值必须为真实列名；结尾带 `?` 的角色可选。

| `chartType` | 字段角色 |
| --- | --- |
| `bar`、`line`、`area-line`、`pictorial-bar` | `xAxis`、`yAxis`（一个或多个数值列） |
| `bar-line` | `xAxis`、`barSeries`（一个或多个）、`lineSeries` |
| `pie`、`donut`、`nightingale-rose`、`treemap`、`funnel` | `name`、`value`、`share?` |
| `sankey` | `source`、`target`、`value` |
| `scatter` | `xAxis`、`yAxis`、`name?`、`size?` |
| `heatmap` | `xAxis`、`yAxis`（均为类目）、`value`（数值） |
| `radar` | `name`、`value`（每行一个非负轴） |
| `sunburst` | `id`、`parent`、`name`、`value`、`share?`（根节点 `parent` 为 `null`） |
| `boxplot` | `category`、`min`、`q1`、`median`、`q3`、`max` |
| `gauge`、`liquid-fill` | `value`（单行，并须为该列给出明确 `formats`） |
| `timeline` | `date`、`name`、`description` |
| `graph` | `graphInput: "object"` 用 `nodes`、`links`（单行内两个 JSON 数组）；`graphInput: "edges"` 用 `source`、`target`、`value?`、`relation?`、`sourceName?`、`targetName?`、`sourceCategory?`、`targetCategory?` |
| `leaflet-map` | `lng`、`lat`、`name`、`value?`（WGS-84 点位地图） |
| `admin-choropleth-map` | `name`、`value`（中国省级行政区设色图） |

## 地图专属规则

### WGS-84 点位图（`leaflet-map`）

- `lng`、`lat` 必须是 WGS-84 十进制度；其他坐标系须先转换再制图。
- 底图固定使用平台内置的 `china-provinces` 资源，不提供街道级瓦片。
- `name` 为地点标签；`value` 将点位大小映射到 6～40px 并显示在提示框中。
- 缺少有效坐标的行无法落图，应修正数据而非静默丢弃。

### 中国省级设色图（`admin-choropleth-map`）

- 边界固定使用平台内置的 `china-provinces` 资源，不下载或缓存外部边界。
- 写出文件前脚本会自动校验所有 `name` 值是否与选定边界属性完全匹配：
  - 默认（省略 `featureNameProperty`，即 `name`）：省级简称，如 `北京`、`广东`、`内蒙古`；
  - `fullname`：官方全称，如 `北京市`、`广东省`；
  - `code`：文本形式行政区代码，如 `110000`。
- 存在任何不匹配地区时直接报错并拒绝写出文件；请修正地区列或指定对应的 `featureNameProperty`。

## 显示设置

`display` 支持 `sort`、`displayLimit` 和 `formats`。排序稳定，空值排在末尾，数值本身不变。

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

百分比格式必须声明 `scale`：`100` 将 `0.25` 显示为 `25%`，`1` 将 `25` 显示为 `25%`。

## 来源引用

读取 `dataset` 文件时会自动将该文件记为图表来源。若数据来自某个已发布 MetricView，请同时写明：

`"source": { "metric": { "metricId": "...", "parameters": { ... } } }`

ID 与参数必须从已接受数据集的指标 recipe 或 `ontoplato-query` 的 `metrics` / `execute-metric` 原样抄录，严禁编造。`metric` 引用优先于自动记录的 `dataset`。两者均缺失时（如仅传内联 `data`），图表只能在当前对话查看，不能加入看板或导出复用。`source` 只接受 `metric` 或 `dataset`，其他键会被拒绝。

## 修改图表

修改输入 JSON 后用相同的 `name` 重新执行命令覆盖即可。`.chart.json` 即图表定义，直接引用生成文件，不要手工修改。若命令报 `MISSING_FIELDS`、边界缺失或校验错误，按报错修正后重跑。
