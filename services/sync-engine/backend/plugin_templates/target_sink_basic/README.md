# DataGov 自定义数据同步目标插件模板

这是一个默认禁用、没有任何目标写入功能的空白模板。它只用于说明 data-sync
`TargetSink` 协议，不能直接用于生产或测试同步。

## 1. 与数据源插件的关系

数据源和数据同步目标是两个独立扩展面，不能把同一个 ZIP 上传到两个入口：

- **数据源连接器包**：上传到「系统设置 → 插件管理」，实现主服务
  `ConnectorExtension`。若声明 `database_like=True`、`sync_supported=True`，data-sync
  会通过主服务 `/data-access/internal/source-rows` 分页读取；源库密码仍只保存在主服务。
- **目标 TargetSink 包**：上传到「数据同步 → 添加目标系统 → 上传实施目标插件」，实现
  本模板协议，负责把治理后的对象、关系、删除事件写入目标系统。

同一种数据库若既要作为来源、又要作为同步目标，应交付**两个 ZIP**，版本和说明中明确它们
是一组配套插件。两个服务通过 manifest、连接器能力矩阵、内部令牌和发布计划共享状态与能力，
不复制源端凭据或直接加载对方 Python 包。

## 2. 必需文件与 manifest

```text
custom_target/
├── plugin.json
├── __init__.py
├── driver.py
├── sink.py
└── README.md
```

`plugin.json` 必须声明：

- `extension_points=["target_sink"]`
- 唯一且稳定的 `target_type`
- 语义化 `version`
- `factory="<包名>.sink:build_sink"`
- `connection_test="<包名>.driver:test_connection"`
- `driver.module`（运行镜像中必须可导入；上传过程不会联网安装依赖）
- `config_schema`（密码、Token、证书等字段必须 `secret=true`）
- 与真实实现完全一致的 `capabilities`

`target_type` 是插件稳定身份，`version` 是不可变制品身份。相同 target_type+version 会被
拒绝覆盖；上传新版本默认切换运行，旧版本继续保留，可在系统插件管理中下载、回切或删除
非运行版本。运行版本必须先切换才能单删；整体删除会清理全部版本和运行目录。

安装器会把包归一化为 `TARGET_PLUGIN_EXTERNAL_ROOT/<target_type>`，所以 factory 和
connection_test 的首段包名必须等于可由 `target_type` 转换得到的 Python 包名。

## 3. TargetSink 必需方法

- `open(context)`：建立连接、校验发布计划、准备结构和幂等索引。
- `write_objects(records)`：批量写对象，按 `class_name + object_id` 幂等。
- `write_relations(records)`：批量写关系，必须有稳定关系身份。
- `delete_objects(records)`：硬删除对象；若不支持必须把 capability 设为 false。
- `tombstone_objects(records)`：写墓碑；若不支持必须设为 false。
- `finish()`：提交/完成并返回对象、关系、删除计数和可验证结果。
- `abort(error)`：失败回滚或关闭资源，可重复调用。

建议同时实现 `delete_relations(records)`。`durable_across_process_restarts=True` 只有在目标端
幂等键和检查点可跨进程恢复时才能声明，否则平台会清理旧检查点后重跑。

## 4. 输入记录

对象记录主要字段：`class_name`、`object_id`、`values`。关系记录主要字段：
`relationship_key/relation_name`、`from_class`、`from_id`、`to_class`、`to_id`、`values`。
删除和墓碑记录保留 `class_name`、`object_id` 及必要的原值。

## 5. 配置和密钥

连接表单由 `config_schema` 自动生成。`host/port/database/schema/username/password` 是标准字段；
额外字段会按 `type` 渲染。公开配置进入 `target.config`，`secret=true` 字段进入加密的
`target.auth_config`。编辑时密钥留空表示沿用已保存值。

## 6. 安全与验收

- 连接测试只能读或 ping，禁止创建表、集合或写测试数据。
- 标识符必须白名单/转义；值必须使用驱动参数或结构化 API。
- 批量大小、并发、超时、重试和响应体必须有上限。
- 不得在日志、异常、manifest、README 或返回值中输出真实凭据。
- 验证安装、启停、重启、连接失败、首次全量、重复全量、增量、删除、墓碑、部分失败、
  进程重启恢复、驱动缺失、断网、离线部署与回滚。
- 只有实际通过的能力才能在 `capabilities` 标为 true；模板保持 `enabled=false`。

## 7. 打包

PowerShell：

```powershell
Compress-Archive -Path .\custom_target -DestinationPath .\custom-target-0.1.0.zip
```

Linux/macOS：

```bash
zip -r custom-target-0.1.0.zip custom_target
```
