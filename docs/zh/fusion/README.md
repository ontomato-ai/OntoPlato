# DataGov 融合文档

本目录记录把 DataGov 治理模块接入 OntoPlato 的过程、结论与待办。两个人协作时，**先读本页**，再按分工读对应文档。

## 阅读顺序

| 顺序 | 文档 | 看什么 |
| --- | --- | --- |
| 1 | [融合评估与分期](2026-12-06-datagov-fusion-assessment.md) | 最初的四条路线判断，以及后来修订成什么样（§8 落地修订是权威） |
| 2 | [交付、联调与双人分工](2026-12-07-datagov-fusion-delivery-and-collaboration.md) | **当前口径在 §7（分工）与 §10（最新融合方案）**；§6.6–§6.27 是按时间追加的施工记录与踩坑 |
| 3 | [平台正式发布对象与回执契约（草案）](2026-12-09-platform-release-object-contract.md) | 同步闭环还缺什么、需要平台确认什么 |
| 4 | [旧数据源到平台连接迁移规则（草案）](2026-12-09-legacy-datasource-migration-rules.md) | 已有旧源的项目怎么迁、写入口怎么冻结 |
| 5 | [融合需求总表](2026-12-09-fusion-requirement-backlog.md) | 前端/后端/数据同步/安全/工程的完整需求清单与台账 ID |
| 6 | [部署前网络检查清单](2026-12-09-deployment-network-checklist.md) | 现场装之前先查什么，脚本怎么跑 |
| 7 | [融合落地说明](2026-12-09-fusion-design-notes.md) | 权限映射、数据源页信息结构、发布清单、执行器基线的设计口径 |
| 8 | [推进记录（2026-12-09 夜）](2026-12-09-fusion-overnight-report.md) | 这一夜做完什么、还堵在哪、明天从哪接手 |

## 一句话现状

单仓、三镜像（界面 / 业务后端 / 同步引擎）均出自本仓；平台是唯一身份来源（管理员→超管、读者→只读）；数据源与数据同步已走平台读取；对话留本产品，平台会话只在显式手势下出现。

剩余三项都需要产品/平台决策：正式发布对象与回执、旧数据源迁移规则、行列数据权限（需先把治理数据注册为平台对象）。

## 分工速查

| 谁 | 管什么 |
| --- | --- |
| 前端 / UI | `applications/data-governance/ui`、`applications/data-governance/panels` |
| 后端 / 平台 | `services/data-gov-api`、`packages/workbench-server` 的 `datagov-*` 路由、`scripts/fusion/data-engine-extension`、`services/sync-engine` |
| 共管 | `scripts/fusion/*` 构建部署验收脚本、`docs/architecture`、本目录 |

对接契约与交接要求见 [交付、联调与双人分工 §7](2026-12-07-datagov-fusion-delivery-and-collaboration.md)。

## 工程侧入口

- 构建：`scripts/fusion/build_fusion_ui.sh`
- 部署：`scripts/fusion/deploy_fusion_preview.sh`
- 验收：`scripts/fusion/verify_fusion.sh`（平台、后端、表读取、会话、预览、浏览器旅程六项）
