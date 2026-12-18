---
name: ontoplato-chart
description: 把已查到的数据画成图看趋势、对比、构成、分布或关系，在地图上看点位或各省分布；按要求换图型、排序或调样式，并用日常语言讲清看点与口径限制。只管单张图或地图：查数和算口径用 ontoplato-analyst / ontoplato-data-retrieval，把图做进业务页面或团队应用用 ontoplato-panel-builder / ontoplato-app-builder，写分析报告或导出 PPT 用 ontoplato-report。
compatibility: 需要 Node.js 24+；纯本地执行，无需服务端凭据。
---

# 图表制作

本技能是 OntoPlato 全平台唯一的 `.chart.json` 图表与地图生成规范。当用户想把已有数据画成图或地图、调整图型与展示样式，或在报告中嵌入图表、供用户钉到个人看板时使用本技能；数据格式校验、来源绑定记录、主题配色与统一渲染交由随包脚本和平台完成。

## 边界与止步条件

- **只做到画图并讲解为止**：用户只想画图、换图型、改排序或微调样式时，生成并展示图表、用日常语言说明看点与限制后即完成，**不要顺带建看板、做页面或写分析报告**。用户想把图表留在个人看板上时，告诉用户在该图表结果上点「钉到看板」，选择自己的标准看板与分组，或新建一个看板页签；保存由用户本人确认，你不代为创建或写入看板。要把图嵌入业务应用页面转 `ontoplato-panel-builder`，要搭整个团队应用转 `ontoplato-app-builder`，明确要求出报告或 PPT 转 `ontoplato-report`。
- **数据须已是最终展示粒度**：计数、汇总、占比、筛选等业务计算归属 MetricView、`ontoplato-analyst` 或 `ontoplato-data-retrieval`。数据未取回或粒度不符时先取数，不要在制图阶段手工算口径或编造数字；本技能只负责列映射、排序、格式化与显示限量。
- **直接选图，少问技术细节**：业务问题和数据形态明确时，按下方对照表直接选定合适图型并生成，不要让用户挑选图型名称、列名或格式参数；仅在比较口径或要画哪组业务指标存在真实歧义时再询问。

## 运行命令与交付方式

脚本纯本地运行（内置 `china-provinces` 边界资源，无需联网或服务端凭据）。从工作区根目录把输入写入 JSON 文件并执行，`<this-skill>` 指本 `SKILL.md` 所在目录：

```sh
node <this-skill>/scripts/index.mjs work/input.json
```

脚本校验字段映射、展示格式、地图区域和行数据可绘制性后，写出 `outputs/<name>.chart.json`（可通过 `ONTOMATO_OUTPUT_DIR` 覆盖输出目录）并打印相对路径。

- **展示与命名**：在对话或报告中用 Markdown 图片语法 `![图标题](outputs/<name>.chart.json)` 引用输出的相对路径。图片说明文本即对话中的图标题，钉到个人看板时作为卡片标题。**不要把标题写进图表文件**，也不要自造配色或手工修改 `.chart.json`。
- **讲解与证据说明**：给出图表的同时，用日常语言点明主要结论，并交代数据覆盖范围、单位、空值与零值的区别；区分图的显示排序/限量（`sort` / `displayLimit`）与上游数据集或 MetricView 截断，存在截断时只陈述已返回范围内的数据。
- **修订与排错**：调整图型、排序、限量、坐标轴或格式时，修改输入 JSON 并用相同 `name` 重跑覆盖。若脚本报 `MISSING_FIELDS`、`MISSING_QUARTILE_COLUMNS`、`PERCENT_SCALE_REQUIRED`、边界地区缺失或数据校验错误，按报错修正字段或源数据后重跑；这些是输入问题，不是平台不支持。
- **对用户说人话**：讲图时用业务名称和单位，不提图型代码、列名、字段角色、`.chart.json` 或指标编号。数据里缺少画图所需的业务数据时，说明缺什么并先取数。用户要的图型或地图确实不在下方对照表内，且核对 `ontoplato-product-guide` 后确认当前版本不支持时，先用最接近的图型满足需要并说明差别，再用 `ontoplato-feedback` 按本轮情况草拟反馈，经用户确认后提交。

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
| `chartType` | 是 | 下表中的图型代码。 |
| `name` | 是 | 输出文件名，不含目录分隔符和扩展名。 |
| `data` | 二选一 | 内联数据行对象数组（与 `dataset` 互斥）。 |
| `dataset` | 二选一 | 工作区数据文件路径：已接受的 `.dataset.json`，或 JSON 行数组 / `{ "rows": [...] }`。 |
| `fields` | 是 | 按下表把字段角色映射到真实列名。 |
| `display` | 否 | 显示设置：`sort`、`displayLimit`、`formats`。 |
| `seriesNames` | 否 | 系列列名到图例名称的映射。 |
| `axisNames` | 否 | `{ "x": "...", "y": "...", "y2": "..." }` 坐标轴名称。 |
| `graphInput` | 关系图必填 | `graph` 必填：`object` 或 `edges`。 |
| `graph` | 关系图可选 | `layout` 选 `force`、`circular` 或 `none`。用 `directed` 控制方向箭头，`showRelationLabels` 控制关系标签。 |
| `featureNameProperty` | 省级设色图可选 | `admin-choropleth-map` 匹配的边界属性：省略为省级简称（`name`），`fullname` 为官方全称，`code` 为行政区代码。 |
| `source` | 否 | 唯一来源绑定对象：只接受 `metric` 或 `dataset` 其一，其他键或同时填写两者会被脚本拒绝。 |

## 选图对照与字段角色

角色值必须为数据中的真实列名；结尾带 `?` 的角色可选。新关系图统一使用 `graph`（承接已退役的 `network-graph`）。

| 适用场景 | `chartType` | 字段角色 |
| --- | --- | --- |
| 分类对比、时间趋势、面积趋势 | `bar`、`line`、`area-line`、`pictorial-bar` | `xAxis`、`yAxis`（单列或多个数值列数组） |
| 量级与比率双轴对比 | `bar-line` | `xAxis`、`barSeries`（一个或多个数值列数组）、`lineSeries` |
| 构成与占比 | `pie`、`donut`、`nightingale-rose` | `name`、`value`、`share?` |
| 面积层级占比 / 阶段转化漏斗 | `treemap`、`funnel` | `name`、`value`、`share?` |
| 流向与分配 | `sankey` | `source`、`target`、`value` |
| 两指标相关性 / 气泡分布 | `scatter` | `xAxis`、`yAxis`、`name?`、`size?` |
| 二维类目矩阵热度 | `heatmap` | `xAxis`、`yAxis`（均为类目）、`value`（数值） |
| 多维指标画像 | `radar` | `name`、`value`（每行一个非负维度） |
| 多层树形构成 | `sunburst` | `id`、`parent`、`name`、`value`、`share?`（根节点 `parent` 为 `null`） |
| 分组离散分布（五数概括） | `boxplot` | `category`、`min`、`q1`、`median`、`q3`、`max` |
| 单个进度或达成率指标 | `gauge`、`liquid-fill` | `value`（单行，且必须在 `display.formats` 中为该列声明明确格式） |
| 按时间顺序的事件节点 | `timeline` | `date`、`name`、`description` |
| 实体关系网络 | `graph` | `graphInput: "object"` 用 `nodes`、`links`（单行内两个 JSON 数组）；`graphInput: "edges"` 用 `source`、`target`、`value?`、`relation?`、`sourceName?`、`targetName?`、`sourceCategory?`、`targetCategory?` |
| 经纬度点位分布（WGS-84） | `leaflet-map` | `lng`、`lat`、`name`、`value?` |
| 中国各省数值分布 | `admin-choropleth-map` | `name`、`value` |

## 显示设置与来源绑定

### 显示设置（`display`）

- `sort`：`{ "field": "<列名>", "order": "asc" | "desc" }` 数组；排序稳定、空值在末尾，不改底层数值。
- `displayLimit`：正整数，仅截断展示条数。
- `formats`：按列名指定 `kind`（`number`、`percent`、`text`、`date`、`currency`），可选 `decimals`（非负整数）和 `currency`。`kind: "percent"` 必须显式指定 `scale`：`100` 把 `0.25` 显示为 `25%`，`1` 把 `25` 显示为 `25%`。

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

主题、配色与安全校验由脚本和平台统一接管（PPT 同样复用 `ontoplato-report` 随包的 `resources/chart-theme.json`），不要传入可执行配置键（如 `formatter`、`renderItem`、`callback` 等）。

### 唯一来源绑定（`source`）

每张 `.chart.json` 最多绑定一个正式来源，决定图表能否跨处结算复用到报告或个人看板：

- **MetricView 路径**：数据来自已发布指标时，显式写入 `"source": { "metric": { "metricId": "...", "parameters": { ... } } }`。严格只允许 `metricId` 与 `parameters` 两键，必须从已接受数据集的指标 recipe 或 `ontoplato-query` 原样抄录，不得编造或附加 `revision`。
- **数据集来源**。读取正式交付的 `outputs/*.dataset.json` 时，脚本默认绑定该文件。读取 `work/` 下的临时行文件时默认仅供预览。需要钉到个人看板复用时，绑定与图中数据实际对应的正式数据集或已发布指标。
- **仅预览限制**：仅传内联 `data` 且无 `source` 时，图表只能用于当前对话预览，无法钉到个人看板。

## 地图专属约束

- **WGS-84 点位地图（`leaflet-map`）**：`lng`、`lat` 须为 WGS-84 十进制度（其他坐标系须先转换）；底图固定使用内置 `china-provinces` 资源，无街道级瓦片；提供 `value` 时点位大小映射到 6～40px 并显示在提示框中；缺少有效坐标的行应修正源数据，不要静默丢弃。
- **中国省级设色地图（`admin-choropleth-map`）**：边界固定使用内置 `china-provinces` 资源，不下载外部边界。脚本写出前会校验每行 `name` 与所选边界属性是否完全匹配——默认（`name`）为省级简称如 `北京`、`广东`、`内蒙古`，`fullname` 为官方全称如 `北京市`、`广东省`，`code` 为文本行政区代码如 `110000`。存在不匹配地区会直接报错拒绝写出，请修正地区列或调整 `featureNameProperty`。
