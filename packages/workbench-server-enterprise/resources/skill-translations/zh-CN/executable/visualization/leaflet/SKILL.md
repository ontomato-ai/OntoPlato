## 使用场景

对话里需要一张可复用的业务地点点位图（门店、站点、设备、项目等）时使用本技能。它产出 `.chart.json` 图文件，平台负责绘制，并可加入看板、对象视图或指标组件。没有坐标的省级数值用 admin-choropleth-map，非地图图表用 echarts。

## 命令

将输入写入 JSON 文件，再执行：

`node skills/leaflet/scripts/index.mjs work/input.json`

用 Markdown 图片引用命令打印的 `outputs/<name>.chart.json` 路径。图片说明就是对话里的图标题，加入看板时成为卡名。图文件本身不写标题。外部环境使用实际安装路径。

## 输入

```json
{
  "chartType": "leaflet-map",
  "name": "store-sales",
  "dataset": "outputs/stores.dataset.json",
  "fields": { "lng": "longitude", "lat": "latitude", "name": "store", "value": "sales" }
}
```

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `chartType` | 是 | 固定为 `leaflet-map`。 |
| `name` | 是 | 输出文件名，不含目录和扩展名。 |
| `data` | 二选一 | 直接写在输入文件里的数据行。 |
| `dataset` | 二选一 | 要读取的数据文件：已接受的数据集文件，或 JSON 行数组/`{ "rows": [...] }`。 |
| `fields` | 是 | 把 `lng`、`lat`、`name` 和可选的 `value` 映射到真实列名。 |
| `display` | 否 | `sort`、`displayLimit` 和 `formats`，与其他图文件相同。 |
| `source` | 否 | MetricView 引用；只接受 `metric` 或 `dataset`，其他键会报错。 |

`dataset` 是命令运行所在工作区目录下的路径；读取后会自动记为这张图的来源。

## 地图规则

- `lng`、`lat` 为 WGS-84 十进制度；其他坐标系先转换再画图。
- 底图只有平台内置的 `china-provinces` 资源，不提供街道级瓦片。
- `name` 是可读的地点标签；`value` 把标记大小映射到 6～40px，并显示在提示中。
- 没有有效坐标的行走不到地图上，应修正数据，不要在这里静默丢弃。

## 来源引用

读取 `dataset` 文件时，该文件会自动记为这张图的来源。数据来自一个 MetricView 时，再写：

`"source": { "metric": { "metricId": "...", "parameters": { ... } } }`

id 和参数从已接受数据集的指标 recipe 或 `ontology-query` 的 `metrics` / `execute-metric` 抄录，不要编造；MetricView 引用优先于自动记录的文件。两者都没有时（例如只有内联 `data`），这张图只能在当前对话查看，不能加入看板或带到别处。`source` 只接受 `metric` 或 `dataset`，其他键会报错。

## 修改

修改输入后用同一个 `name` 重新执行命令。图文件就是地图本身，直接引用生成的文件，不要手工编辑。命令报告角色缺失或文件无效时，按提示修正列名后重跑。
