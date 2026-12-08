# 管理数据源

对项目内数据源做登记、改名、设置调整或删除；删除会清理平台侧依赖，不接触上游数据。

## 操作
- `register_file`：登记已上传的结构化文件（Excel/CSV/JSON/Parquet/SQL）。文件标识给一个即可，优先级 `file_path`（工作区相对路径，如 `uploads/file_x_表.sql`）→ `file_id` → `object_key` → `attachment_id` → `file_name`（仅项目内唯一时）；解析不出会回 `accepted_params`/`received`/`candidates`，按它给的重试，**不要自己拼路径、不要猜参数名**。`.sql` 的下一步是「检查 SQL dump」→「导入 SQL dump」。
- `register_relational`：登记 MySQL/PostgreSQL 等连接，需 `type` + `host` + `port` + `database` + `username` + `password`。
- `rename` / `update_settings`：改名（`name`）、描述（`description`）、标签（`tags`）。
- `delete`：传 `datasource_ids`（一个即单删，多个即批删）。**必须先 `ask` 取得用户确认**，说明将删哪些源、结构/行及上传原件（`purge_files` 默认 true，可设 false 保留原件），字段映射标失效、复核候选作废、知识来源保留并标记已删；不撤销目标端已发布数据、不取消在途同步。确认后带 `user_confirmed=true`；返回 `deleted` 计数及 `dependents_cleanup` 清理摘要。

## 文件登记与业务行导入
- 早先的 `register_staging`（把 Agent 抽取好的表**内联**写进一个"托管容器"）**已删除**：真机上它为 12 张表拼出 129 KB 内联 payload，而且建出来的源**没有源文件**——说不清这份数据从哪来，回读/重导/审计都断在中间。
- 规整原件与脚本产物使用「逐表导入项目数据源」，提交各表的实际文件、来源和可核对的行数。用户选择手工模板导入时使用页面入口。
- 模板契约与参考模板用「检查工作簿结构」拿（不传 `file_path` 也能拿契约）；脚本产物写进工作区 `outputs/` 再导入（行完全不经过模型输出）。要覆盖旧数据：导入时给目标 `datasource_id` 并选整表替换；要补抽/追加：同一份模板文件再导一次（按行键幂等去重）。**不要**为此新建"容器"。要平台按本体规则批量造数就用「生成样例数据」——产出的也是同一份模板工作簿。
- 逐表导入可提供数据源显示名和字段中文名。模板导入按模板约定声明中文名行，表的中文业务名取自工作表名或显式说明。
- 风险等级 ≠ 需要用户确认：只有「不可逆 / 跨系统 / 需要业务判断而依据不足」才抛给用户（本工具仅 `delete`），其余由 Agent 自主决策并执行。

原子业务 Tool，不是流程执行器；多步计划由 Harness Agent 使用 DeepAgents 原生工作区/shell 能力完成。
