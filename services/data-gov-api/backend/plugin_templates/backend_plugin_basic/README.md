# DataGov 公共自定义插件模板

这是一个没有任何业务功能的空白模板。`Plugin.register()` 不注册扩展点，清单默认
`enabled=false`。请在完成开发、测试和安全评审后再启用。

## 1. 目录和命名

```text
custom_plugin_template/
├── plugin.json
├── __init__.py
├── routes.py
├── connector.py
└── README.md
```

开发前必须修改：

1. `plugin.json.name`：全局唯一且长期稳定，建议 `company.feature_name`。
2. `version`：使用语义化版本，不覆盖发布过的版本语义。
3. `display_name`、`description`、`plugin_type`、`extension_points`。
4. 完成实现和验收后才把 `enabled` 改为 `true`。

插件 ZIP 可以直接包含上述文件，也可以外包一层目录。安装后平台会按插件名称归一化为
`storage/plugins/external/<package_name>`，不要依赖上传 ZIP 的原始目录名。

## 2. 当前允许的扩展点

### `api.router`

- 在独立模块定义 FastAPI `APIRouter`，由 `Plugin.register()` 调用
  `context.register_router(router)`。
- 使用现有身份、RBAC、项目隔离、审计和 `BaseResponse` 规范。
- 禁止增加绕过 ToolGateway、授权、治理门禁或项目边界的隐藏写接口。
- 路由失败必须返回可定位错误，不吞异常、不伪造成功。

### `data_access.connector`

- 实现 `BaseConnector` 的 `connect`、`fetch_schemas`、`fetch_schema`、有界分页
  `preview_data`、`execute_query`、`close`。
- 通过 `ConnectorExtension` 注册 `type`、展示名、分类、能力、表单 Schema 和驱动状态。
- 在线数据库声明 `database_like=True`；允许进入同步来源链路时再声明
  `sync_supported=True`。
- 密码、Token、证书字段必须在 `form_schema` 标记 `secret=true` 和
  `write_only=true`，由统一密钥服务保存。
- Schema 必须返回稳定表/列物理身份、主外键、索引、注释和规范数据类型；分页不能把整表
  加载进内存。

当前没有正式开放的扩展点不要自行声明。前端页面、数据库迁移、后台任务、权限自动注册等
仍需平台版本支持，不能只写进 `plugin.json` 就假定生效。

## 3. plugin.json 定义规则

- 本地 Python 插件必须声明 `name` 和 `version`。
- `runtime` 使用 `local_plugin`；独立服务走远程服务注册，不使用本模板。
- `plugin_type` 应与真实能力一致，例如 `host_plugin` 或 `connector`。
- `extension_points` 只列实际完成并注册的能力。
- `permissions` 不会自动创造 RBAC 权限；使用平台已有权限，新增权限需平台评审。
- `frontend_entries` 只有平台支持的入口才允许声明，不允许加载互联网脚本。
- 依赖其他插件时声明 `dependencies`，并在启动时失败闭环，不能静默降级成错误行为。

## 4. 安全要求

- 插件是受信任的服务器端 Python 代码，只允许超级管理员安装。
- 禁止安装时或运行时执行 `pip/apt/yum/npm`、远程脚本和动态代码下载。
- 纯 Python 私有依赖可以随插件包 vendor；原生驱动必须进入经过审计的定制后端镜像。
- 禁止在源码、清单、日志、异常、响应、缓存、临时文件中写入真实密码、Token、私钥或客户数据。
- 文件访问必须限制在插件被授权的存储范围，拒绝 `..`、绝对路径、符号链接逃逸。
- 所有外部请求必须有 Host/协议白名单、连接和读取超时、响应大小上限及 SSRF 防护。
- SQL 值必须参数化；表名/列名必须经白名单和方言引用，禁止拼接用户输入。
- 业务数据按项目和用户隔离；不得读取其他项目、系统库或计划外资源。
- 不得修改平台数据库 Schema、迁移历史、插件状态文件或其他插件目录。

## 5. 生命周期与兼容

- 安装/启停可能发生在长运行 API/Worker 中，模块导入必须幂等。
- `register()` 不得启动无限循环、阻塞线程或在导入阶段连接外部系统。
- 停用后路由/连接器会卸载；资源关闭和缓存失效必须可重复执行。
- 配置字段升级保持向后兼容；破坏性变化提升主版本并提供显式迁移方案。
- 当前插件系统不提供插件数据库 migration 生命周期；需要表结构时应先推动平台扩展该能力。
- 插件状态和安装包会持久化，但发布前仍要验证备份、升级和回滚路径。

## 6. 依赖规范

- 优先使用主项目已锁定依赖，避免重复携带大型 SDK。
- vendor 依赖必须包含许可证、固定版本和漏洞扫描结果。
- 不允许修改 `sys.path` 指向客户目录、用户目录或网络挂载脚本。
- 不允许与平台包同名，尤其是 `app`、`services`、`plugins`、`fastapi`、`sqlalchemy`。
- 驱动不可用时应报告结构化状态并禁用入口，不能让应用启动失败。

## 7. 测试要求

至少覆盖：

- 清单加载、重复加载、启用、停用和热加载。
- 非管理员安装被拒、ZIP 路径穿越/符号链接/超大文件被拒。
- API 权限、项目隔离、输入边界、错误格式和敏感信息脱敏。
- 连接器正确/错误凭据、超时、多 Schema 同名表、分页、类型、主外键、索引和关闭连接。
- 进程重启、插件升级、旧配置读取、依赖缺失和离线断网运行。
- 与当前后端、AI Worker、文件 Worker 的导入兼容，不影响无关模块启动。

## 8. 上线前检查清单

- [ ] 插件名称、版本、扩展点和能力声明准确。
- [ ] `enabled=false` 仅在模板阶段保留；正式包启用前已完成全部测试。
- [ ] 没有真实凭据、客户文件、日志、缓存、虚拟环境和构建产物。
- [ ] 没有动态下载安装依赖或访问未经批准的外部地址。
- [ ] 所有密钥字段均为 secret/write-only，响应和日志无泄露。
- [ ] 所有读取有范围、分页、超时和大小限制；所有写入有权限、审计和恢复策略。
- [ ] Windows/Linux 离线环境的文件名大小写、编码和依赖均验证通过。
- [ ] 已完成代码评审、依赖许可证检查、漏洞扫描和回滚演练。

## 9. 打包

PowerShell：

```powershell
Compress-Archive -Path .\custom_plugin_template -DestinationPath .\custom-plugin-0.1.0.zip
```

Linux/macOS：

```bash
zip -r custom-plugin-0.1.0.zip custom_plugin_template
```

上传前解压自检，确认只包含插件源码和说明文件。平台不会替插件安装依赖，也不会把
`plugin.json` 中尚未支持的声明自动变成运行能力。
