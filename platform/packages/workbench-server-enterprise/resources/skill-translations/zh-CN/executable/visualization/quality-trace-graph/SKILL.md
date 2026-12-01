## 质量追溯图

将质量追溯查询返回的对象及关系渲染为有向证据图，说明批次如何流向最终产品、哪些产品接收了召回批次，以及追溯链条中哪些环节缺少记录。
仅展示提供的数据，不访问 M3、查询平台或其他 API，也不编造业务关系。

## 适用场景

- 查询结果包含多跳起点、终点对象和关系名称。
- 需要同时展示批次、工序执行、装配、检验、召回决策和产品。
- 需要强调风险锚点、不良或召回对象、受影响产品、无后续记录的分支。
- 关系方向及含义比数值权重更重要。

柱状图、折线图、饼图、散点图、热力图、漏斗图、地图、树图、旭日图和仪表盘等数值图表使用 `echarts`。加权的起点—终点—数值流向可使用桑基图，不要用桑基图替代质量证据路径。

## 输入示例

```json
{
  "data": {
    "nodes": [
      {"id": "BAT-0014", "name": "BAT-0014", "type": "batch", "status": "risk", "isAnchor": true},
      {"id": "PE-00116", "name": "PE-00116", "type": "process-execution"},
      {"id": "BAT-0092", "name": "BAT-0092", "type": "batch", "status": "recalled"}
    ],
    "links": [{"source": "BAT-0014", "target": "PE-00116", "relation": "consumed_by", "pathType": "derived"}]
  },
  "title": "BAT-0014 下游产品谱系",
  "layout": "layered",
  "direction": "LR",
  "maxNodes": 120
}
```

| 参数 | 必填 | 说明 |
|---|---|---|
| `data` | 是 | `{nodes, links}`、`{nodes, edges}`，或至少包含 `source`、`target` 的连线数组。 |
| `title` | 否 | 图标题，默认英文标题为 Quality Traceability Graph。 |
| `layout` | 否 | 使用确定性的 `layered` 分层布局。 |
| `direction` | 否 | `LR` 从左到右（默认），`TB` 从上到下。 |
| `maxNodes` | 否 | 节点上限 10～200，默认 120，超限优先保留锚点附近节点。 |
| `anchorId` | 否 | 单个锚点 ID，与节点的 `isAnchor: true` 优先级相同。 |
| `anchorIds` | 否 | 多个锚点，如产品调查锚点和缺陷批次风险锚点。 |

连线集合支持 `links/edges/relations`，端点支持 `source/from/src`、`target/to/dst`，关系名支持 `relation/relationName/edge_name/type`。
节点字段支持 `id/object_id/code`、`name/label`、`type/object_type` 和 `status/state`。
带命名空间的 ID 保持原值用于连接；展示标签默认取最后一个冒号后的业务键，例如 `quality_traceability_demo_batch:BAT-0014` 显示为 `BAT-0014`。

## 对象类型与状态

推荐类型：

- `batch`：原料、中间或成品批次。
- `process-execution`：工序或生产执行。
- `assembly-event`：装配事件；`inspection-event`：检验事件。
- `recall-decision`、`quality-decision`：召回或质量处置决策。
- `product`：产品实例或序列号。
- `material`、`part`、`component`：物料、零件、组件。
- `supplier`、`customer`：供应商、客户。
- `shipment`、`order`、`work-order`：物流和业务单据。

推荐状态：`normal`（普通对象）、`risk`（风险锚点）、`recalled`（已召回）、`defective`（不良）、`affected`（受影响）、`missing`（数据缺口或无后续记录）、`isolated`（孤立对象）。
真实对象存在但缺少后续记录时，保留对象并设置 `broken: true` 或 `status: "missing"`，不要伪造业务事件。

## 关系与证据规则

1. 连线必须来自查询结果或明确的业务外键。不要因共用设备、人员或供应商等弱关联扩大影响范围。
2. 关系名必须与箭头方向一致，使用实际本体关系，如 `consumes`、`produces`、`uses_batch`、`creates`、`recalls_batch`。为便于下游阅读而反转工序到批次的 `consumes` 时，使用明确的逆向显示名，如 `consumed_by`。
3. `pathType: "direct"` 表示直接关系，`pathType: "derived"` 表示经过中间批次或事件推导的关系，通过线型及提示区分。
4. 锚点必须来自当前问题或查询结果。示例 `BAT-0014` 仅用于测试，不能成为固定默认值。
5. 环路、重复节点或连线、缺失端点、缺失锚点和截断会记录在 `meta.warnings`。环路保留并渲染，调用方应核查关系方向。

## 建议验证问题

展示 BAT-0014 的下游谱系，突出召回批次 BAT-0092、最终产品 SN-2025-0001 以及没有后续记录的 BAT-0052 分支，显示所有关系名。
换用不同批次 ID 和产品序列号再次验证，确保锚点、标题、节点和路径来自当前输入。
