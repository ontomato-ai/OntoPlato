# 需求与架构决策

## 2026-12-14 · 平台项目按需开通、同步读取按域归属

- 现象：平台用户打开工作台带 `projectId=2` 时 502「项目不存在或不可用」；数据同步页显示 0 条。
- 根因：治理项目只在人工建时存在；同步页读接口靠静态「域→项目」映射，换域即失效。
- 修复：`/api/v1/platform/session` 首次访问幂等创建项目（id=平台 projectId，`config.platform_domain_id` 记录归属）；
  桥接改调 `/api/v1/platform/projects?subject=域:用户`，只读该域所属项目；部署脚本 `ensure_sync_worker/bridge` 参数化。
- 防再犯：新环境先跑 `post_deploy.sh` 的 worker/bridge/自检三步；映射错误只会返回空列表，不会报错。

## 2026-12-19 · 格物数据同步（B）与建模（A）分工

- 用户拍板：按《格物融合进度与数据同步分工》执行，B 负责同步消费已发布结果、预检/资格/范围预览/批次/任务/进度/失败/取消/重试/对账；A 负责格物应用壳、建模、映射与正式发布，不互相覆盖共享文件。
- 现状：远端没有 `feature-datagov-fusion-fix` 分支；最新为 `origin/feature-datagov-fusion` @ `1b00dcc0`（A 的 cleanup + 域内会话交换修复），作为 B 基线。155 格物只有建模面板；`data-gov-api` 未带同步 UI/代理配置，`sync-engine` 为 `offline` 模式且批次/目标为 0。
- 约定：B 在 `applications/gewu-data-sync/` 交付域组件 + 投影 + 面板；不整页 iframe、不直连同步引擎/数据库。平台类型表无同步读法/操作，属缺平台能力，先做只读契约验证并登记缺口。
- 详见 `docs/design/2026-12-19-gewu-data-sync-b.md`。
