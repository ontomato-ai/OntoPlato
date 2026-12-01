# 基础设施与运行前提

本主题说明业务问数取数和运维诊断共同依赖的运行前提。先按问题只选择一个专题；不要把逐项检查所有前提当成固定诊断流程。

| 目标 | 读取文件 |
| --- | --- |
| 哪个服务或依赖是最早不可用的一环 | `services.md` |
| 当前有效的非敏感配置是否能解释失败阶段 | `configuration.md` |
| 页面/API 授权或数据可见范围是否符合当前身份 | `permissions.md` |
| 本体元数据、可见范围或实际数据事实是否符合查询 | `metadata.md` |

这些文件保存稳定含义和取证方向，不保存服务地址、密钥、命名空间、模型参数、用户权限或 schema 的当前值。

## 故障模式

现象特征匹配时才读取；条目只提供候选方向，结论必须回到当次证据。

| 现象特征 | 条目 |
| --- | --- |
| 结果或表格出现 `****` 占位符 | [结果出现脱敏占位符的机制分流](desensitized-placeholder-mechanism-triage.md) |
| 页面/接口不可用或入口缺失，指向授权 | [权限配置缺失导致页面不可访问或数据脱敏](missing-permission-config-blocks-access-or-masks-data.md) |
| 业务知识保存失败 | [业务知识向量化失败导致无法保存](business-knowledge-vectorization-failure-blocks-saving.md) |
| 本体服务启动失败，或启动后元数据存储缺失 | [系统索引与表初始化失败导致启动或链路异常](system-index-and-table-init-failure-causes-startup-or-link-errors.md) |
| 本体类/字段/关系定义与查询或数据源映射不一致 | [Schema/元数据不一致导致查询异常](schema-metadata-mismatch-causes-query-errors.md) |
| 查询合法且执行成功，但结果为空或与业务基准不一致 | [数据关系缺失或标识不一致导致查询无结果](missing-or-inconsistent-data-relations-cause-empty-results.md) |

现行取数链路和数据集回执边界见 [业务数据取数](../standard-query-turn/index.md)。
