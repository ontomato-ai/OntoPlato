# 连接图与其关系列表

在组件参考中查看图与关系列表的数据端口，用 `panel type` 查看具名读法。面板只消费关系标识与两端，不在源码中声明 `fk`、`n:n`、`graph` 的物理实现；`n:n` 的中间表映射以 `ontoplato-model-builder` 的 `get-ontomap` 为准。在图或选择器中称呼对象类型时，使用本体模型中记录或选项的标签；编辑对象类型时使用原始 `showName`。

图与其关系列表共用一个公开选中状态。类型图把它声明为 `object-union`，可容纳所列本体层、显式 `objectTypes` 或两者之中某一类型的一个对象；值含 `className` 与 `primaryKey`：

```json
{
  "selected": {
    "type": {
      "kind": "object-union",
      "layers": ["fact", "capability", "governance", "product"],
      "objectTypes": ["platform:OntologyType"]
    },
    "deepLink": true
  }
}
```

两个投影（`InstanceGraph`、`ObjectRelations`）都在 `inputs` 与 `outputs` 中声明 `selected`，两处放置都把 `inputs.selected` 与 `outputs.selected` 接到该状态，从而保持两边选中同步。关系列表的 `neighbors` 读参数 `node` 映射到它的 `selected` 输入（`"params": { "node": { "input": "selected" } }`）。关系列表还会写出 `start` 与 `visibleRelationKinds`；`visibleRelationKinds` 只能接到与组件页上该端口类型相同的状态。它的只读输出包括 `status`、`edgeCount` 与 `label`。清空 `ObjectList` 勾选会写入 `[]`；若这些勾选用于筛选图，而清空筛选应显示全部节点，就把 `[]` 映射为 `null`——显式的空数组会让图显示空集。

自定义 `nodes` + `edges` 的图（`RecordGraph`）中，双击节点或边会选中它并发出带 `{ className, primaryKey }` 引用的 `choose`，与 `ObjectList` 的 `@choose` 激活事件一致。见 `sdk read docs/components/RecordGraph.md`。
