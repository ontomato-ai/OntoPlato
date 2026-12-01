## 同比环比计算

适用于同比、环比、增长率、变化趋势和跨期比较。根据用户问题选择实际存在的时间字段和数值字段。

## 标准命令

将输入写入 JSON 文件，再执行：

`node skills/growth-rate-calc/scripts/index.mjs work/input.json`

命令将结果写入 `outputs/` 并打印文件路径，在 Markdown 中引用该路径。
外部环境使用实际安装路径。

## 输入参数

| 参数 | 必填 | 说明 |
|---|---|---|
| `data` | 是 | 数据行数组，每行是一个对象。 |
| `timeField` | 否 | 时间字段；省略时按字段特征识别。 |
| `valueField` | 否 | 数值字段；省略时结合问题与字段特征识别。 |

优先选择明确表示日期、时间的字符串字段，其次是月、年、季度字段，字段值应可按时间排序。
常见格式为 `YYYY-MM-DD`、`YYYY-MM`、`MM`、季度及年份。
数值字段应为可计算的 `number`，优先匹配用户明确提出的金额、数量、收入、GDP 或人数等指标。
例如数据包含 `月份` 和 `销售额`，用户询问销售额环比时，设置 `timeField="月份"`、`valueField="销售额"`。

## 计算规则

计算前按 `timeField` 使用字符串 `localeCompare` 升序排序。

- 环比增长率 =（本期值 − 上期值）÷ 上期值 × 100%。首期或上期值为零时返回 `null`。
- 同比增长率 =（本期值 − 上年同期值）÷ 上年同期值 × 100%。少于 12 期或上年同期值为零时返回 `null`。
- 增长率保留两位小数。

## 输出

结果包含 `success`、`timeField`、`valueField`、`results` 和 `summary`。
`results` 中每期包含 `period`、`value`、`momGrowth`（环比）、`yoyGrowth`（同比）。
`summary` 包含 `totalPeriods`、`totalGrowth`、`avgValue`、`maxValue` 和 `minValue`。
解释结果时使用中文业务名称，保持原始字段键和数值不变。
