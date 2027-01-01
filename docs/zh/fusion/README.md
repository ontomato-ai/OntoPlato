# DataGov 融合

DataGov 作为平台应用提供治理工作台和数据同步入口。本文面向部署和运维人员，说明应用可见性、数据隔离和部署验证。

- 在启用 `GEWU_NATIVE_PROJECT_ID` 的格物项目里，发布与同步只使用 OntoPlato 原生实例目标。同步页不再自动把平台数据源生成 PostgreSQL / MySQL 数据库目标，也不再把目标库密码复制到同步引擎；旧直连目标在该项目下停用。未启用原生实例的项目仍保留原有平台数据源目标发现。

## 应用与权限

- 在工作台打开数据治理应用。应用入口和面板授权按平台域配置。
- 应用可见不代表拥有治理项目访问权限。治理服务按平台域与治理项目的绑定隔离数据。
- 数据同步引擎在宿主模式下运行，通过治理后端读取发布所需的运行时上下文。

## 按域模型推理

- 融合模式下，模型凭据与默认模型配置统一由平台在 **系统设置 → 模型配置** 按域维护，格物工作台不再单独保存或复制明文密钥。
- `datagov-backend` 与 `datagov-worker` 按已验证的项目归属域，通过 `agent-runtime` 的按域只授推理接口（使用 `DATAGOV_MODEL_INFERENCE_TOKEN` 鉴权）调用本域的默认对话模型与默认向量嵌入模型，不同域之间互不串用；在平台修改或轮换本域默认模型后立即生效，无需重启服务。
- 本域未配置平台默认模型时，拥有本域模型管理权限的成员可在格物输入框模型入口直接跳往平台 **系统设置 → 模型配置**；无权成员仅看到联系本域管理员的提示，不会出现无效跳转。

## 建模、发布与实例同步

在格物对话框中，可以让建模助手核对当前工作稿的对象身份、字段映射和关系实现情况。新建对象在来源单一、物理主键明确且字段完整时可使用有序主键生成稳定标识。来自不同渠道的编号不能直接视为同一个对象；请先确认跨来源对应规则。仅语义和待实现关系保留在本体定义中，不写入实例外键。

**发布本体到 OntoPlato** 使用已保存的工作稿更新 JSONRule，不要求先固化格物版本，也不会派发实例数据。**数据发布** 是另一项操作。选择 OntoPlato 原生实例目标时，须指定通过校验的正式版本，只允许手动全量同步。同步启动时，原生目标按已审批计划执行显式迁移（如有改名或改类型）和物化（补表、补列、补 n:n 表），再经内部批量接口执行对象/关系 upsert 与精确 delete。未绑定、未核验或未获批时，不要改选普通数据库目标来代替原生写入。

原生写入默认关闭。管理员须在格物与同步服务中指定同一项目，在同步服务中配置项目域实际使用的独立 PostgreSQL 目标，并在格物服务中授权本次计划。授权范围除对象字段、关系和主键外，如计划包含对象/属性改名或类型变更，还须在 `GEWU_NATIVE_APPROVAL.migrations` 中逐条列出；每次迁移请求只提交一个显式操作。n:n 关系若连接字段不是对象主键，还须在 `GEWU_NATIVE_APPROVAL.edge_keys` 中声明源/目标连接字段及类型。只读连接检查不等于批次写入授权。更换域配置、版本或映射后须重新核对。

## 部署与验证

1. 先按 [安装 OntoPlato](../deployment/install.md) 部署平台，在 `.env` 的 `COMPOSE_FILE` 中叠加 `deploy/docker-compose.datagov.yml`，再执行 `python3 deploy/prepare-env.py .env`。DataGov 与平台所需共享密钥（包括 `ONTOMATO_QUERY_SERVICE_TOKEN`）缺失时会自动生成，已有值会保留。治理与同步内部 URL、PostgreSQL 连接地址由 overlay 推导。启动治理后端、执行器、Redis 与同步引擎。主流水线会构建 `ontoplato-data-gov-api`、`ontoplato-sync-engine` 和 `ontoplato-data-gov-dag`。DAG worker 与同步引擎同源，包含 DAG 脚本所需的 Node 24 和 JDK 21。治理与同步前端资源打包在 `ontoplato-data-gov-api` 镜像内。
2. 格物（`app-datagov-workbench`）是平台内置应用：应用声明与内置面板随镜像发布，数据引擎启动时自动对账注册并进入域默认侧栏，无需手工登记应用或改库补权限；用任一域成员打开「格物」，确认能正常进入本域的治理项目，并在本域配置默认模型后发起对话验证推理链路。
3. 核对同步引擎健康状态与宿主模式（容器内网 `http://datagov-sync-api:19081/health` 与 `/runtime-mode`），确认同步页面可访问且发布 worker 正常处理批次；通过 `docker compose ps` 检查 `datagov-backend`、`datagov-worker`、`datagov-sync-api`、`datagov-sync-worker`、`datagov-sync-dag` 与 `datagov-redis` 均处于健康状态。

## 存量 5.0 融合部署升级

- **未启用 `deploy/docker-compose.datagov.yml` 的核心部署**：不受影响，无需改动 `.env` 或编排文件。
- **已启用 `deploy/docker-compose.datagov.yml` 的存量 5.0 站点**：**仅替换镜像不会接通格物的平台模型**（界面会提示“格物尚未接入本域的平台模型”）。升级最小步骤如下：
  1. 同步更新 `deploy/docker-compose.datagov.yml`。
  2. 执行 `python3 deploy/prepare-env.py .env` 补齐缺失的 DataGov 密钥（包括 `DATAGOV_MODEL_INFERENCE_TOKEN`，已有值保持不变）。
  3. 重建并拉起受影响的三个服务：`docker compose up -d --wait agent-runtime datagov-backend datagov-worker`（同时更新 `workbench` 与 `data-engine` 镜像）。
  4. 从 `v5.0.0-rc.43` 升级到 `v5.0.0-rc.44` 时，同步新版 `deploy/docker-compose.datagov.yml` 并重建 `datagov-sync-dag`：它改为引用正式发布的 `ontoplato-data-gov-dag` 镜像并带有 Watchtower scope 标签，不再需要站点本地构建；后续 `rc` 更新由 Watchtower 与其他治理容器一同完成。
