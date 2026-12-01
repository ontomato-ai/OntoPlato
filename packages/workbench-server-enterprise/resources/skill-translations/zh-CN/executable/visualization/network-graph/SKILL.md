## 网络关系图

根据输入的实体节点和关系连线渲染通用网络，突出实体连接及交互探索；不推断或创建输入中不存在的关系。
适用于客户与产品关联、供应商网络、组织关系、知识图谱和依赖网络。
质量追溯、批次谱系、召回影响、证据路径或追溯缺口应使用 `quality-trace-graph`；数值图表及桑基图等加权流向图使用 `echarts`。

## 输入示例

```json
{
  "chartType": "network-graph",
  "title": "供应商关系网络",
  "data": {
    "nodes": [
      {"id": "S-01", "name": "供应商甲", "type": "supplier", "status": "normal"},
      {"id": "P-01", "name": "产品 X", "type": "product", "isAnchor": true}
    ],
    "links": [{"source": "S-01", "target": "P-01", "relation": "供应"}]
  },
  "layout": "force",
  "directed": true,
  "showRelationLabels": true,
  "anchorIds": ["P-01"],
  "maxNodes": 150
}
```

## 参数

| 参数 | 必填 | 说明 |
|---|---|---|
| `data` | 是 | `{nodes, links}`、`{nodes, edges}` 或含起终点字段的关系行数组。 |
| `title` | 否 | 展示标题。 |
| `chartType` | 否 | 固定为 `network-graph`，默认即此值。 |
| `layout` | 否 | `force`（默认）、`circular`，或提供节点坐标时使用 `none`。 |
| `directed` | 否 | 是否显示箭头，默认 `true`。 |
| `showRelationLabels` | 否 | 是否显示边上关系名称，默认 `false`，减少拥挤。 |
| `anchorId` / `anchorIds` | 否 | 需强调的节点 ID，必须来自当前问题或输入。 |
| `maxNodes` | 否 | 节点上限 10～300，默认 150，优先保留锚点附近及度数较高的节点。 |
| `idField` / `nameField` / `typeField` / `statusField` | 否 | 节点字段映射，默认识别 `id`、`name`、`type`、`status` 等常见名称。 |
| `sourceField` / `targetField` / `relationField` | 否 | 连线字段映射。 |
| `width` / `height` | 否 | 最小画布尺寸，单位为像素。 |

## 数据规则

- 节点 ID 必须唯一且稳定，连线必须引用已有节点。
- 节点 ID 支持 `id/object_id/code`，标签支持 `name/label/title`。
- 连线集合支持 `links/edges/relations`，端点支持 `source/from/src` 和 `target/to/dst`，关系标签支持 `relation/relationName/edge_name/type`。
- 输入关系行数组时，仅根据端点 ID 和已有标签派生节点，不推断额外业务关系。
- 重复节点和连线会去重，端点缺失的连线会跳过，并记入 `meta.warnings`。
- 超过 `maxNodes` 时优先保留指定锚点附近的节点，其次保留度数高的节点；元数据报告截断。
- `layout: "none"` 使用节点数值型 `x`、`y`；坐标缺失时退回 `force`。
- 仅在提供有效数值权重时，边权重才影响线宽；这并不表示流量图。
- 状态和类型仅控制视觉强调，不构成风险或因果事实。

## 输出

返回 `{html, meta}`。`html` 为完整页面；`meta` 包含 `skillId`、`chartType`（均为 `network-graph`）、`title`、`dataRows`、`nodeCount`、`linkCount` 和 `warnings`。
