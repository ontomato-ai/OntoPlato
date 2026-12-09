> 本文档自 DataGov 融合实施过程迁入，随本仓分发；如需追溯原始提交，请见 `feature-datagov-fusion` 分支历史。

# 平台正式发布对象与回执契约（草案）

状态：待平台侧确认。本文只定义契约，不含实现；融合后的同步模块要区分"演练数据"与"可对外负责的发布"，必须先有这个对象。

## 为什么需要

现状：`GET /api/datagov-sync/releases?page=1` 能读出批次（`status`、`progress_percent`），但批次是**合成夹具**——没有版本、没有质量结论、没有目标资格、没有校验和，也没有可查询的回执。这类数据可以用来演示界面，**不能**用来放行真实同步，否则出问题无法界定"发布的是哪一版、凭什么发布、目标当时是否可用"。

## 发布对象

一个发布对象代表"某一份本体版本，经质量门禁后，被允许写入某些目标"的一次决定。它不是执行批次：批次是执行记录，发布对象是**决定记录**。

| 字段 | 含义 | 约束 |
| --- | --- | --- |
| `id` | 发布对象标识 | 全局唯一、稳定 |
| `domainId` | 所属域 | 与平台域一致 |
| `ontologyRevisionId` | 被发布的本体修订 | 必须存在且已冻结；发布后不可变 |
| `planHash` | 发布计划（映射 + 目标 + 范围）的哈希 | 计划任何变化都产生新对象 |
| `qualityGate` | 质量结论（通过/豁免/阻断 + 依据） | 必须能追溯到具体发现项 |
| `targets[]` | 目标系统与资格（`{targetId, adapter, eligible, reason}`） | 不合格目标不得出现在可执行列表 |
| `state` | `draft` / `approved` / `executing` / `succeeded` / `failed` / `revoked` | 只能前进或终止，不允许回退 |
| `createdBy` / `createdAt` | 发起者与时间 | 发起者必须是域内成员 |
| `supersedes` | 被取代的上一对象 | 同一计划只允许一个有效对象 |

## 回执

回执是**对象状态的可查询证据**，不是一个布尔值。

```json
{
  "releaseId": "rel-…",
  "state": "succeeded",
  "planHash": "…",
  "ontologyRevisionId": "rev-…",
  "targets": [
    { "targetId": "m3-primary", "status": "succeeded", "rowsWritten": 1280, "verifiedAt": "…" },
    { "targetId": "smartqa", "status": "skipped", "reason": "not eligible" }
  ],
  "attempts": 1,
  "asOf": "2026-12-09T…Z"
}
```

## 端点（只读先行）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/datagov-sync/release-objects?page=` | 列出发布对象（非执行批次） |
| GET | `/api/datagov-sync/release-objects/:id` | 单个对象与当前状态 |
| GET | `/api/datagov-sync/release-objects/:id/receipt` | 回执（按目标聚合） |

写入端点（`approve` / `execute` / `revoke`）**不在本草案范围**：先有只读契约与真实数据，再谈写。

## 不变量

1. 同一 `domainId + ontologyRevisionId + planHash` 只能有一个非终态对象；
2. 发布对象一旦 `approved`，`planHash` 与 `targets` 不可修改；要改必须新建对象并 `supersedes` 旧的；
3. 回执只反映对象状态，不等于目标数据的最终事实；目标侧必须能独立回读；
4. 合成/演练批次不得进入发布对象列表，或必须以 `synthetic: true` 明确标注并在任何"可放行"判断中被排除。

## 融合侧接线（本契约就绪后）

1. 平台侧新增只读读取（与 `datagov-sync` 同构：域授权 + 应用准入 + 只读）；
2. 面板中继把发布对象与回执投影给同步页；
3. 同步页在"发布"标签下区分"演练批次"与"正式发布对象"；
4. 在正式对象可用之前，界面只能显示演练数据，且必须明确标注，不得出现"已发布成功"的措辞。

## 当前状态

- 已有：批次读取（合成数据）。
- 缺失：发布对象、回执、质量门禁结论、目标资格。
- 结论：**正式同步放行仍阻塞**；本契约供平台侧排期与评审使用。
