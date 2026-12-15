# 查询后台任务结果

查询后台任务或文件接入作业的实际状态，并区分执行状态和业务结果。结果过大时会被有界截断（保留首尾）。

## 使用边界

- `task_id` 由业务 Tool 返回；文件接入的 `fob_...` 作业也可用 `job_id` 查询，限当前项目。
- 文件作业的 `status=completed` 表示接入编排结束；`materialization` 单独回读真正的行物化 task_id。
- Celery `SUCCESS` 表示函数执行结束；还需检查 `business_status`，如 `admission_source_changed` 表示准入被阻断。
- `UNKNOWN` 表示没有任务结果或实时执行证据，可能编号不存在或结果已过期；不能当成排队。`state_verified` 标识是否有状态证据。
- 不要轮询过密；配合 `job_list` 判断任务是否还在跑。
