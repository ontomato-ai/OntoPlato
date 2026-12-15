# 融合落地说明：权限、数据源页、发布与执行器

这份文档把四条"要设计才能动手"的需求写成可执行口径。每条都对应台账编号。

## 一、平台角色与治理权限的映射（R-20261209-0017）

现状：平台用户进来自动开通治理账号并加进项目，但没有"谁对应谁"的书面规则，也没有撤销路径。建议口径：

| 平台侧 | 治理侧 | 说明 |
| --- | --- | --- |
| 域成员（普通） | 项目成员 + 只读角色 | 能看不能改 |
| 域管理员 | 项目成员 + 系统管理员（含超管标记） | 能改，审计里是本人 |
| 移出域 | 下次请求拒绝 | 不删历史审计，只失权 |
| 跨域访问 | 拒绝 | 域即租户边界 |

撤销路径要落在"身份桥"上：每次换会话时校验平台成员资格，而不是只在开通时检查一次。

**待确认**：平台侧是否能在会话交换时稳定返回成员状态（当前只有校验接口，没有域成员列表）。

## 二、数据源页的信息结构（R-20261209-0023）

结论先说：**原页面不动，平台纳管连接只能作为"连接来源"的只读提示出现**。上一版把整页替换成平台连接面板，已经回退（数据源不止数据库，还有文件与 API 接入）。

- 有自有数据源的项目：页面保持左树 + 右画布；顶部可放一行只读提示"数据库连接由平台统一纳管"，20 字以内；
- 有历史旧源的项目：旧源仍在原树里，标"只读冻结"，不给编辑/删除入口；
- 没有数据源的项目：保留原能力页（上传文件 / 新增连接）；
- **不做**：平台表清单、平台连接选择器这类替换性界面。

## 三、发布清单（R-20261209-0026）

目标：客户现场拿到一个包，装完、升级完，版本对得上。

| 项 | 要求 |
| --- | --- |
| 版本号 | 平台、业务后端、同步引擎、界面产物同一版本号 |
| 镜像矩阵 | 每个镜像记录 tag + digest，写进发布单 |
| 迁移 | 平台库与业务库迁移脚本一条链，带顺序与回滚 |
| 离线包 | 包含全部镜像、迁移脚本、校验和；不含明文密钥 |
| 验收 | 干净机器安装一次 + 升级一次 + 回滚一次 |

## 四、执行器与后台进程基线（R-20261209-0027）

仓库已声明（`services/data-gov-api/compose.fusion.yml`）：

- 镜像与 backend 同源；
- `entrypoint: python` + `command: -m services.execution_supervisor`（默认入口是许可证适配器，会 chown 只读挂载导致崩溃重启）；
- `EXECUTOR_PROCESSES=ai,data,control,scheduler`；本仓镜像没有 `/opt/data-sync`，sync/dag 由独立同步引擎承担；
- 健康检查 `python -m services.execution_supervisor --health`，起始期 60 秒。

客户现场的 `docker-compose.consolidated.yml` 也应使用同一段（175 已改，镜像 `repo-20261209e`）。

## 五、空态与引导（R-20261209-0028）

决定：融合外壳关闭产品自带的新手引导（已实现）；各模块空态暂不做统一改造，避免与平台引导重复即可。

## 六、已关闭：表端点游标（R-20261209-0024）

数据源页回退后，平台侧表端点已随扩展 jar 下线（实测 404），该需求不再适用，关闭。

## 七、运维脚本（2026-12-09 夜）

| 脚本 | 用途 | 已验证 |
| --- | --- | --- |
| `scripts/fusion/check_host_network.sh` | 部署前网络体检（防火墙兜底 REJECT、网络 internal、容器到宿主端口/外部库可达） | 175 实测：23306 可达；18080/3000 属预期不可达 |
| `scripts/fusion/post_deploy.sh` | 部署收尾：模型投影 + 网络体检 + 可选验收；区分平台引擎与业务引擎 | 175 实测通过（模型更新 3/4，网络通过） |
| `scripts/fusion/project_platform_model.py` | 从平台读默认模型、解封密钥、幂等写入通用/轻量配置 | 连续两次：新建 → 更新，无重复 |
| `scripts/fusion/release_manifest.py` | 生成发布清单：版本、提交、镜像 id/digest、界面产物校验和、迁移脚本 | 175 实测：192 个迁移脚本 + 界面 108 文件校验和 |

## 八、两处口径修订（同日）

1. **R-20261209-0016 旧数据源迁移** —— 不再适用。数据源页回退后，数据源仍由本产品后端提供，平台侧不再有"连接目录"承接方，迁移脚本没有落点。旧源继续留在原表，仅按 0023 的口径做只读标记。
2. **R-20261209-0023 数据源页** —— 不改代码。既然平台连接不参与数据源，页面保持原样即为正确；只在有旧源的项目里给"只读冻结"标记（如后续确需）。
3. **R-20261209-0024 表端点游标** —— 端点已随扩展 jar 下线（404），关闭。

## 九、0017 已落地：平台成员在每次换会话时校验（2026-12-10）

| 层 | 实现 |
| --- | --- |
| 平台 | `GET /api/domain-members/:domainId`（workbench-server，机器对机器）：用 `DATAGOV_ASSERTION_SECRET` 对 `domainId.timestamp` 做 HMAC，120 秒时钟偏差内有效；直接查 `sys_domain_membership` + `sys_user`（库 `ontoplato_engine`） |
| 治理后端 | `platform_bridge._assert_platform_member`：每次 `/api/v1/platform/session` 都调用平台成员接口；非成员返回 403 `platform_membership_revoked`；平台不可达返回 503（失败即拒绝，不降级放行） |
| 部署 | workbench 增加 `DATAGOV_ASSERTION_SECRET`、`DATA_ENGINE_DATABASE_URL`、`DATAGOV_API_URL`、`DATAGOV_SYNC_READ_SOCKET` 与 `./live-sync-ipc:/sync` 挂载；后端增加 `PLATFORM_MEMBERS_URL` 与 `PLATFORM_ASSERTION_SECRET` |

实测：

- 成员（df-zckuid-a）换会话 200，拿到 access token；
- 伪造非成员断言（`641489841650000:999999999999999999`）→ 403 `platform_membership_revoked`；
- 无签名访问成员接口 → 401；
- 验收脚本五项全过（平台/后端/会话/预览/旅程）。

注意：调试过程中断言密钥曾出现在终端输出里，**该环境密钥应当轮换**（同时更新平台与后端两份）。

## 十、台账范围修正（2026-12-10）

原来的 `R-20261209-0007`～`0010`（工作流审批待办页、取消运行中实例、`decider=model`、换版后旧实例推进）已从需求台账删除。

原因：平台确实有 praxis 工作流能力（`packages/workbench-server/src/api/routes/praxis.ts`、`docs/zh/capabilities/actions-and-workflows.md`），但它属于**平台本体管理**，不属于 DataGov 融合模块；放在融合台账里会让人误以为融合产品自带工作流。工作流需求应在平台自己的台账跟踪。

同类待确认：`R-20261209-0012`（agent-runtime 多实例）也是平台侧能力，如需移出请说明。

## 十一、数据同步模块接线（2026-12-10）

**代码归属**：同步模块的前后端都已在本仓 `services/sync-engine/`（`backend/` FastAPI、`frontend/` Vue），镜像由这两个目录的 Dockerfile 构建；旧仓 `data-gov-*` 里的 `data-sync-service/` 只是历史副本，融合部署不再使用（退场见 R-20261209-0005）。

**仍保留的“插件”只是接入缝，不是外部代码**：

| 缝 | 位置 | 作用 |
| --- | --- | --- |
| 远程插件登记 | `services/data-gov-api/backend/plugins/remote_service.py` | 把同步服务登记为 `remote.data_sync_service`，声明 API 前缀与 UI 入口 |
| API 代理 | `services/data-gov-api/backend/app/middleware/plugin_api_proxy.py` | 校验登录身份后注入 `X-Data-Sync-Token`，把 `/api/v1/application/*` 转给同步引擎 |
| 预览静态托管 | `scripts/fusion/serve_readonly_preview.py` | 融合预览下直接托管 `services/sync-engine/frontend/dist` |

**内部令牌必须两端一致**：后端 `DATA_SYNC_INTERNAL_TOKEN` 与同步引擎同名变量不同值时，所有同步接口都会 403「独立同步需要有效管理员访问密钥」——这是本次“数据同步打不开”的直接原因之一。部署时以同步引擎的值为准写进后端环境。

**遗留清理（已完成）**：`app/api/plugin_ui_proxy.py` 原先还会回退到本机旧目录 `data-sync-service/frontend/dist`；融合镜像里不存在该目录，只会掩盖“远端 UI 不可达”。已删除该回退与无用的媒体类型辅助函数，远端不可达时明确返回 502。
