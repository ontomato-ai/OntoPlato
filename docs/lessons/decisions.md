# 需求与架构决策

## 2026-12-14 · 平台项目按需开通、同步读取按域归属

- 现象：平台用户打开工作台带 `projectId=2` 时 502「项目不存在或不可用」；数据同步页显示 0 条。
- 根因：治理项目只在人工建时存在；同步页读接口靠静态「域→项目」映射，换域即失效。
- 修复：`/api/v1/platform/session` 首次访问幂等创建项目（id=平台 projectId，`config.platform_domain_id` 记录归属）；
  桥接改调 `/api/v1/platform/projects?subject=域:用户`，只读该域所属项目；部署脚本 `ensure_sync_worker/bridge` 参数化。
- 防再犯：新环境先跑 `post_deploy.sh` 的 worker/bridge/自检三步；映射错误只会返回空列表，不会报错。
- 2026-12-21：iframe 主线 `feature-datagov-fusion` 以最新 develop 为基线，选择性移植 V2 建模 Skill/治理元数据/审查与同步目标自动化提交；未带入 `feature-datagov-fusion-fix` 的原生工作台面板改造。两项改造在 fix 分支存在不代表在主线存在，PR 前要按分支核对。
