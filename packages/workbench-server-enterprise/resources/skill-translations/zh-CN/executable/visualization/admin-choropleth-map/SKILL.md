## 使用场景

对话里需要一张可复用的中国省级行政区数值填色图时使用本技能。它产出 `.chart.json` 图文件，平台负责绘制，并可加入看板、对象视图或指标组件。每行都有坐标时用 leaflet，非地图图表用 echarts。

## 命令

将输入写入 JSON 文件，再执行：

`node skills/admin-choropleth-map/scripts/index.mjs work/input.json`

用 Markdown 图片引用命令打印的 `outputs/<name>.chart.json` 路径。图片说明就是对话里的图标题，加入看板时成为卡名。图文件本身不写标题。外部环境使用实际安装路径。

## 输入

```json
{
  "chartType": "admin-choropleth-map",
  "name": "sales-by-province",
  "dataset": "outputs/province-sales.dataset.json",
  "fields": { "name": "province", "value": "sales" },
  "display": { "formats": { "sales": { "kind": "number", "decimals": 0 } } },
  "source": { "metric": { "metricId": "metric-id", "parameters": {} } }
}
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `chartType` | 是 | 固定为 `admin-choropleth-map`。 |
| `name` | 是 | 输出文件名，不含目录和扩展名。 |
| `data` | 二选一 | 直接写在输入文件里的数据行。 |
| `dataset` | 二选一 | 要读取的数据文件：已接受的数据集文件，或 JSON 行数组/`{ "rows": [...] }`。 |
| `fields` | 是 | 把 `name` 和 `value` 映射到真实列名。 |
| `featureNameProperty` | 否 | `name` 列匹配的边界属性：省略为简称，`fullname` 为全称，`code` 为行政区代码。 |
| `display` | 否 | `sort`、`displayLimit` 和 `formats`，与其他图文件相同。 |
| `source` | 否 | MetricView 引用；只接受 `metric` 或 `dataset`，其他键会报错。 |

`dataset` 是命令运行所在工作区目录下的路径；读取后会自动记为这张图的来源。

## 地区匹配

边界是平台内置的 `china-provinces` 资源；本技能不下载、不缓存边界。写文件前会逐个核对 `name` 列与所选边界属性，并列出资源中不存在的值。值必须与该属性完全一致：

- 默认（`name`）：省级简称，如 `北京`、`广东`、`内蒙古`；
- `fullname`：官方全称，如 `北京市`、`广东省`；
- `code`：文本形式的行政区代码，如 `110000`。

匹配不到内置地区的值会被报告，且不会写出文件。应修正地区列或传入它使用的属性，不要另引边界来源。

## 来源引用

读取 `dataset` 文件时，该文件会自动记为这张图的来源。数据来自一个 MetricView 时，再写：

`"source": { "metric": { "metricId": "...", "parameters": { ... } } }`

id 和参数从已接受数据集的指标 recipe 或 `ontology-query` 的 `metrics` / `execute-metric` 抄录，不要编造；MetricView 引用优先于自动记录的文件。两者都没有时（例如只有内联 `data`），这张图只能在当前对话查看，不能加入看板或带到别处。`source` 只接受 `metric` 或 `dataset`，其他键会报错。

## 修改

修改输入后用同一个 `name` 重新执行命令。图文件就是地图本身，直接引用生成的文件，不要手工编辑。命令报告角色缺失或文件无效时，按提示修正列名后重跑。
