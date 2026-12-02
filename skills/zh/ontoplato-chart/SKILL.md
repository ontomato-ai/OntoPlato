---
name: ontoplato-chart
description: 从查询结果或数据集生成并修订 OntoPlato 可复用的 .chart.json 图表与地图文件，统一覆盖 13 类常规统计/关系图表、WGS-84 点位地图与中国省级设色地图。
compatibility: 需要 Node.js 24+；纯本地执行，无需服务端凭据。
---

# 图表制作

本技能是 OntoPlato 全平台唯一的 `.chart.json` 图表与地图生成规范。当对话需要一张可进入看板、对象视图、分析报告或指标组件的图表或地图时使用本技能：它生成平台可复用的 `.chart.json` 文件，平台负责统一渲染并在绑定 MetricView 时按当前参数重新取数。

## 命令与运行说明

脚本纯本地运行（内置 `china-provinces` 地图边界资源，无需联网或服务端凭据）。从工作区根目录将输入写入 JSON 文件并执行，其中 `<this-skill>` 指本 `SKILL.md` 所在目录：

```sh
node <this-skill>/scripts/index.mjs work/input.json
```

脚本校验数据行与字段映射后，将结果写入 `outputs/<name>.chart.json`（可通过 `ONTOMATO_OUTPUT_DIR` 覆盖输出目录）并打印相对路径。

- 在对话或报告中以 Markdown 图片语法引用输出的 `.chart.json` 路径；图片说明文本就是对话中的图标题，加入看板时自动成为卡片名称，**不要把标题写进图表文件**。
- 输入数据行必须已是最终展示粒度：计数、汇总、占比等业务计算归属 MetricView 或 `ontoplato-data-retrieval` 取数逻辑；本技能只负责列映射、排序、格式化与显示限量。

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
| `chartType` | 是 | 下表中的图表或地图类型。 |
| `name` | 是 | 输出文件名，不含目录分隔符和扩展名。 |
| `data` | 二选一 | 内联数据行对象数组（与 `dataset` 互斥）。 |
| `dataset` | 二选一 | 工作区中的数据文件路径：已接受的 `.dataset.json`，或 JSON 行数组 / `{ "rows": [...] }`。 |
| `fields` | 是 | 按下表把字段角色映射到真实列名。 |
| `display` | 否 | 显示设置：`sort`、`displayLimit`、`formats`。 |
| `seriesNames` | 否 | 系列列名到图例名称的映射。 |
| `axisNames` | 否 | `{ "x": "...", "y": "...", "y2": "..." }` 坐标轴名称。 |
| `graphInput` | 关系图必填 | `graph` 必填：`object` 或 `edges`。 |
| `featureNameProperty` | 省级设色图可选 | `admin-choropleth-map` 匹配的边界属性：省略为简称（`name`），`fullname` 为全称，`code` 为行政区代码。 |
| `source` | 否 | 唯一来源绑定对象：只接受 `metric` 或 `dataset` 其一，其他键或同时填写两者会被拒绝。 |

## 图型与字段角色

角色值必须为数据中的真实列名；结尾带 `?` 的角色可选。其中 `graph` 承接已退役的 `network-graph`，新图表统一使用 `graph`。

| 类别 | `chartType` | 字段角色 |
| --- | --- | --- |
| 柱/折/面积/象形柱 | `bar`、`line`、`area-line`、`pictorial-bar` | `xAxis`、`yAxis`（单列或多个数值列数组） |
| 双轴柱折组合 | `bar-line` | `xAxis`、`barSeries`（一个或多个数值列数组）、`lineSeries` |
| 饼图/环形/南丁格尔玫瑰 | `pie`、`donut`、`nightingale-rose` | `name`、`value`、`share?` |
| 矩形树图 / 漏斗图 | `treemap`、`funnel` | `name`、`value`、`share?` |
| 桑基图 | `sankey` | `source`、`target`、`value` |
| 散点图 / 气泡图 | `scatter` | `xAxis`、`yAxis`、`name?`、`size?` |
| 热力图 | `heatmap` | `xAxis`、`yAxis`（均为类目）、`value`（数值） |
| 雷达图 | `radar` | `name`、`value`（每行一个非负维度） |
| 旭日图 | `sunburst` | `id`、`parent`、`name`、`value`、`share?`（根节点 `parent` 为 `null`） |
| 箱线图 | `boxplot` | `category`、`min`、`q1`、`median`、`q3`、`max` |
| 仪表盘 / 水球图 | `gauge`、`liquid-fill` | `value`（单行，且必须在 `display.formats` 中为该列声明明确格式） |
| 时间线 | `timeline` | `date`、`name`、`description` |
| 关系图 | `graph` | `graphInput: "object"` 用 `nodes`、`links`（单行内两个 JSON 数组）；`graphInput: "edges"` 用 `source`、`target`、`value?`、`relation?`、`sourceName?`、`targetName?`、`sourceCategory?`、`targetCategory?` |
| WGS-84 点位地图 | `leaflet-map` | `lng`、`lat`、`name`、`value?` |
| 中国省级设色地图 | `admin-choropleth-map` | `name`、`value` |

## 地图专属规则

### WGS-84 点位地图（`leaflet-map`）

- `lng`、`lat` 必须是 WGS-84 十进制度；其他坐标系须先转换再制图。
- 底图固定使用平台内置的 `china-provinces` 资源，不提供街道级瓦片。
- `name` 为可读地点标签；提供 `value` 时将点位大小映射到 6～40px 并显示在提示框中。
- 缺少有效坐标的行无法落图，应修正源数据而非静默丢弃。

### 中国省级设色地图（`admin-choropleth-map`）

- 边界固定使用平台内置的 `china-provinces` 资源，不下载或缓存外部边界。
- 写出文件前脚本会自动校验每一行的 `name` 值是否与所选边界属性完全匹配：
  - 默认（省略 `featureNameProperty`，即 `name`）：省级简称，如 `北京`、`广东`、`内蒙古`；
  - `fullname`：官方全称，如 `北京市`、`广东省`；
  - `code`：文本形式行政区代码，如 `110000`。
- 存在任何不匹配地区时直接报错并拒绝写出文件；请修正地区列或指定对应的 `featureNameProperty`。

## 显示设置与主题规范

`display` 支持 `sort`、`displayLimit` 和 `formats`：

- `sort` 为 `{ "field": "<列名>", "order": "asc" | "desc" }` 数组；排序稳定、空值始终排在末尾，且不修改底层数值。
- `displayLimit` 为正整数，仅截断展示条数。
- `formats` 按列名指定展示格式，`kind` 支持 `number`、`percent`、`text`、`date`、`currency`，可选 `decimals`（非负整数）与 `currency`。百分比格式（`kind: "percent"`）必须显式声明 `scale`：`100` 将 `0.25` 显示为 `25%`，`1` 将 `25` 显示为 `25%`。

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

主题与配色由平台在渲染时按统一设计令牌自动应用（PPT 渲染同样复用 `ontoplato-report` 随包的 `resources/chart-theme.json`）。请勿自造配色方案、不要把标题写进图表文件，也禁止在图表配置中使用可执行键（如 `formatter`、`valueFormatter`、`renderItem`、`callback` 等，校验器会直接拒绝）。

## 唯一来源绑定

每张 `.chart.json` 最多绑定一个正式来源，覆盖 **MetricView** 与 **取数 `.dataset.json`** 双路径：

- **MetricView 路径**：数据来自已发布指标时，显式写入
  `"source": { "metric": { "metricId": "...", "parameters": { ... } } }`。
  该对象采用严格契约，**只允许 `metricId` 与 `parameters` 两个键**（不要附加 `revision` 等多余字段）。`metricId` 与 `parameters` 必须从已接受数据集的指标 recipe 或 `ontoplato-query` 的 `metrics` / `execute-metric` 原样抄录，严禁编造。
- **取数数据集路径与 `work/` / `outputs/` 复用边界**：读取 `dataset` 文件且未显式指定 `source` 时，脚本自动把该路径记录到 `ontomato.dataset.path`；但只有指向正式交付产物（`outputs/*.dataset.json`）的 `ontomato.dataset` 才能被报告/看板结算复用。若仅用于临时制图而传入了 `work/` 下的行文件（如 `work/rows.json`），必须同时显式提供 `"source": { "metric": ... }` 或改读正式 `outputs/*.dataset.json`；否则自动写出的 `work/` 路径不具备跨处结算复用能力。
- **优先级与互斥**：显式 `source` 优先于自动记录的 `dataset`；`source` 只接受 `metric` 或 `dataset` 其一，同时填写或传入其他键会被拒绝。
- **无来源限制**：两者均缺失时（如仅传内联 `data`），图表仅限当前对话预览，无法加入看板或跨处复用。

## 修改与排错

修改输入 JSON 后用相同的 `name` 重新执行命令覆盖即可。`.chart.json` 即正式图表定义，直接引用生成文件，不要手工修改。若命令报 `MISSING_FIELDS`、`MISSING_QUARTILE_COLUMNS`、`PERCENT_SCALE_REQUIRED`、边界地区缺失或校验失败，按报错修正字段或数据后重跑。
