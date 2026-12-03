# 将存量定时任务升级为统一任务触发

在首次启用统一任务触发（Task Triggers）的版本启动前执行一次本切换流程。本流程适用于应用形态的 `platform_task` / `platform_task_run` 表结构以及旧 `trigger_def` 表结构；全新部署无需转换。数据引擎、工作台与前端镜像必须同步切换。

## 替换应用前的准备工作

- 准备好配套的目标版本镜像，并记录旧镜像摘要。完整备份 `.env`、Compose 文件及部署数据（包括数据引擎库 `DATA_ENGINE_DB` 与平台主库 `POSTGRES_DB` 的数据库备份以及运行时文件）。保留现有运行时密钥：转换工具不会解密或重封成员的后台凭据。
- 检查更早期存储格式。含 T4 `platform_task.target` 列的数据源以及数据引擎库中缺少 `creator_id` 列的 `platform_task_credential` 表，须先完成应用形态转换；工作台库中的 `scheduled_tasks` 与 `scheduled_task_credentials` 只要表仍存在（即使为空表）就会阻断预检，必须先行退役；工作台库中的 `scheduled_task_runs`、`analysis_schedule_rules` 以及数据引擎库中的 `write_task`、`write_task_result` 在存在存量记录时会阻断预检，须在本次切换前按源版本批准流程完成导入或清理。转换工具会在 `check` 阶段硬拒绝上述未解决的源表或源数据行，不会将其当作全新站点处理；4.x 的 `analysis_schedule_rules` 转换是发版迁移的前置步骤，不属于本工具职责。
- 在维护窗口内暂停自动更新并阻止新请求进入，等待已派发运行（含 Java 写入）全部结束。保持 PostgreSQL 运行，停止所有旧数据引擎与工作台进程（如启用了 `watchtower` 先停掉）。若仍有记录处于运行中，切勿直接用 SQL 改写终态：应按原配置拉起旧服务等待其自然收敛后再停止并重新检查。

## 预检与应用

在部署目录中选择目标镜像但不启动应用，使用目标部署的 Compose 文件及与应用相同的数据库配置（`data-engine` 使用 `DATA_ENGINE_DB` / `DATA_ENGINE_JDBC_URL`；工作台覆写使用 `POSTGRES_DB` 或 `DATABASE_URL` / `PG_CONNECTION_STRING` 与 `PG_SCHEMA`）。对于未显式设置时区的旧 Trigger 定义，命令会使用部署时的 `TZ`，因此转换期间请保持原 Java 时区与 Compose 项目名。不要打印数据库凭据。

```sh
docker compose run --rm --no-deps --entrypoint java data-engine \
  -cp '/app/lib/*:/opt/datarag/lib/*' io.ontomato.dataengine.schedules.TriggerUpgrade check
```

> 兼容提示：历史脚本中的 `check enterprise` / `apply enterprise` 写法仍受支持，与 `check` / `apply` 行为一致。

`check` 不写库，按域输出预期的定义数、运行记录数以及 `{domainId,oldTaskId,triggerId}` 映射。在执行 `apply` 之前必须处理完所有报告项：特别是未标记的调用函数的本体任务，同域内必须有且仅有一个已发布的包装 Action；迁移标记必须解析到同域已有的 Trigger；无关 ID 冲突属于错误，不能覆盖现有定义。

确认无误后将 `check` 替换为 `apply` 再次执行，并留存输出作为切换证据。`apply` 会复跑校验、保留两边来源标识、将已标记任务的运行记录归并到目标 Trigger、核对结果计数，并退役旧调度表与标记。工作台引用转换复用同一按域映射，旧执行结果链接保留原运行 ID，不改写对话或文件。在已转换过的库上重复运行不会重复导入定义或记录。

确认转换成功后再启动新版服务栈，并在验收完成前保留旧镜像与备份。验收时核对预期计数、代表性历史记录（含失败原因与结果链接）、停用/暂停任务状态，以及 `/schedules` 与 `/ontology/assets/triggers` 在各自框架中打开同一批定义，确认已标记任务只有一条定义且历史完整。不要仅为验收升级而触发真实业务写入。

## 切换说明与回滚

- 协调受影响的部署：切换前暂停自动更新、留存旧镜像与数据库备份、按 Compose 项目逐个执行 `check`/`apply`，验收新版本后再恢复自动更新。
- 在线部署须手动执行上述 Compose 流程：Watchtower 无法代为完成数据转换。跨主版本升级必须先跑完前置转换并调用本工具后再启动新服务。
- 若转换失败，切勿启动新服务；修正报告的源数据行后重跑 `check` 与 `apply`。如需回滚，保持新服务停止，还原配套的数据引擎库与平台主库备份、对应运行时数据以及旧配置与旧镜像。结构回滚无法撤销切换后已发生的业务写入。
