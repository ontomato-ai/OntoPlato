# 管理逐批建模（Walkthrough）

逐批确认建模的状态入口：把“AI 一次建完”改成“用户逐批确认、逐项推进、已确认事实复用”。

本工具是**原子状态工具**，不是流程执行器，也不调用 LLM：

- `start`：创建一次 walkthrough（项目 + 维度 + 批次大小），生成批次计划；
- `state`：读取 walkthrough 摘要、当前批次、进度；
- `batch`：读取某一批的待确认 items（默认当前批）；
- `stage_items`：AI 把本批候选写成 pending（不自动接受、不自动写本体）；`n- `suggest`：把 AI 建议挂到现有条目的 `proposal.ai_suggestion`，不改变 item 状态，由用户决定是否采纳；
- `resolve`：保存用户对 items 的 accept/edit/reject/defer 裁决（不直接写本体）；
- `commit_batch`：把本批已接受项通过现有确定性服务落库（表/字段裁决写建模草稿 decisions；关系候选走关系候选确认）；
- `advance`：当前批完成后推进到下一批；
- `close`：暂停/关闭 walkthrough。

## 支持的维度（MVP）

- `source`：按数据源分组，3–5 张表/批；items 为 `table_boundary`（表边界/处置）。
- `object`：对象/属性候选，1–2 张表/批；items 为 `object_candidate`（含属性清单，可勾除字段）。`n- `field_mapping`：对象属性尚未覆盖的源字段，20 个/批；items 为 `field_disposition`（接受=忽略，拒绝=保留待映射）。`n- `relation`：关系候选 pending 队列，1–5 条/批；items 为 `relation_candidate`。

不支持时明确返回 `unsupported_dimension`，不要静默降级。

## 跨维度推进（2026-10-28）

同一项目只允许一个 active walkthrough。跨维度时：

1. `state` 确认当前批已 completed；
2. `advance` 推进；没有下一批时 walkthrough 变 completed；
3. `state` 确认无 active；
4. 再按新维度 `start`，沿用 scope/ontology_id。

`source` 只写表边界决策，不会生成对象/属性；对象/属性要在 `object` 维度再生成。不要把 source 的 draft 决策当成“对象已创建”。

## 关键约束

- items 只是工作队列；**业务事实仍落建模草稿 decisions / relationship_candidate_reviews / 本体**。
- `stage_items` 只能写 pending；不能覆盖已 accepted/rejected/applied 项。
- `commit_batch` 只处理当前批已 resolved 的项；失败返回冲突，不标记完成。
- 表/字段 item 的 `proposal.boundary` / `decision.boundary` 必须使用 `modeling_decisions` 现有词表，不要自造。
- 每批确认后调用 `advance`；最后一批后 walkthrough 关闭。

## item 输入形态

```json
{
  "item_type": "table_boundary",
  "item_key": "table:47:crm_customer",
  "source_refs": [{"kind":"table","datasource_id":47,"table_name":"crm_customer"}],
  "proposal": {"boundary":"core_object","actions":[],"needs_user":false},
  "evidence": {"table_comment":"客户主表","column_count":23}
}
```

## 返回

- `walkthrough`：id、dimension、status、current_batch_no、batches 摘要、summary；
- `batch`：batch_no、title、status、items[]、summary（pending/accepted/...）；
- `commit_batch`：applied_refs、draft revision / relation resolved 摘要。




