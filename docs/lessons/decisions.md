# 需求与架构决策

## 2026-12-14 · 平台项目按需开通、同步读取按域归属

- 现象：平台用户打开工作台带 `projectId=2` 时 502「项目不存在或不可用」；数据同步页显示 0 条。
- 根因：治理项目只在人工建时存在；同步页读接口靠静态「域→项目」映射，换域即失效。
- 修复：`/api/v1/platform/session` 首次访问幂等创建项目（id=平台 projectId，`config.platform_domain_id` 记录归属）；
  桥接改调 `/api/v1/platform/projects?subject=域:用户`，只读该域所属项目；部署脚本 `ensure_sync_worker/bridge` 参数化。
- 防再犯：新环境先跑 `post_deploy.sh` 的 worker/bridge/自检三步；映射错误只会返回空列表，不会报错。

## 2026-12-20 · 数据同步平台读法不要等外部指定（用户纠偏）
- 平台无法指定读法；OntoPlato 与格物是同一代码仓库、同一数据库，B 可以直接扩展 contracts read-owners / workbench-server handler / data-engine-core 与 DataAdapter，并可直接读取同一库的数据表；不再以「需平台属主指定读法/接口」为阻塞。
- 后续按 docs/design/2026-12-20-datasync-target-shape-plan.md 的 P1→P5 直接实施：先 platform:SyncBatch 等同步对象读法 + 具名操作 + 投影接线，再 DataAdapter 批量写与调度身份。
