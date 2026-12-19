# 经验积累

## 2026-12-14 · 平台项目按需开通、同步读取按域归属

- 现象：平台用户打开工作台带 `projectId=2` 时 502「项目不存在或不可用」；数据同步页显示 0 条。
- 根因：治理项目只在人工建时存在；同步页读接口靠静态「域→项目」映射，换域即失效。
- 修复：`/api/v1/platform/session` 首次访问幂等创建项目（id=平台 projectId，`config.platform_domain_id` 记录归属）；
  桥接改调 `/api/v1/platform/projects?subject=域:用户`，只读该域所属项目；部署脚本 `ensure_sync_worker/bridge` 参数化。
- 防再犯：新环境先跑 `post_deploy.sh` 的 worker/bridge/自检三步；映射错误只会返回空列表，不会报错。

## 2026-12-19 · 同步代理只验登录不验项目，可跨项目读批次

- 现象：登录用户带任意 `project_id` 请求 `/api/v1/application/releases` 经治理代理到 sync-engine，不存在的项目也返回 200 空列表；普通用户可读别的项目批次/目标。
- 根因：`PluginApiProxyMiddleware` 只验 JWT 用户有效性就加 `x-data-sync-token` 转发，sync-engine 信任该跳并只按 `project_id` 过滤。
- 修复：代理转发前按首方 API 同口径 `verify_project_access(project_id, user, db)`；失败返回 404（不泄露项目存在性）。已重建 155 的 B data-gov-api 镜像验证：无权项目 404、无令牌 401、自有项目 200。
- 详见 `docs/design/2026-12-19-gewu-data-sync-b.md` 6.6。
