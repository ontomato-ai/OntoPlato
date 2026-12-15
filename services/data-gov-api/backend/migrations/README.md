# 数据库迁移唯一入口

主后端的结构变更只允许通过 `backend/alembic/versions/` 发布。

- 已有 PostgreSQL：由 `python scripts/bootstrap_deployment.py` 执行
  `alembic upgrade head`；部署脚本使用当前 backend 镜像启动一次性临时容器，完成后立即删除。
- 真正空的 PostgreSQL：初始化器建立当前 ORM 基线，经过结构校验后才写入
  Alembic head。
- 存在业务表但缺少 `alembic_version` 的数据库会被拒绝 stamp，必须先明确
  其历史版本和修复路径。

不要在此目录新增或手工执行 SQL 补丁。这样会绕开版本图和结构校验，并造成
“revision 已到 head、物理 Schema 仍不一致”的生产事故。
