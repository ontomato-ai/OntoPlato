# 智能数据治理平台后端

FastAPI 后端服务，负责项目、数据接入、知识提取、本体建模、数据映射、数据同步、AI 工作台、Skill/Tool 治理、记忆和审计。

## 当前架构

AI 主链路统一为 DeepAgents Harness Agent：

- API 入口：`app/api/ai_runtime.py`
- 运行时服务：`services/ai_runtime/`
- DeepAgents 适配：`services/ai_runtime/deepagents_kernel.py`
- ToolGateway：`services/tools/`
- Skill 包：`skills/<skill_key>/SKILL.md`
- Tool 包：`tools/<tool_key>/TOOL.md`
- 统一模型网关：`services/model_gateway.py`

页面按钮、AI 工作台自然语言、附件任务和模块入口都进入统一 Harness Agent。

## 技术栈

- FastAPI
- PostgreSQL + pgvector
- Redis / Celery
- LangGraph / LangChain / DeepAgents
- `data-sync-service` 发布执行层（ReleaseBatch/ReleaseTask，支持 M3/MQL/SmartQA）
- 本地治理产物存储（`object://`）

## 启动

```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8080
```

Docker:

```bash
cd backend
docker compose build backend celery-worker
docker compose up -d postgres redis
docker compose run --rm --no-deps \
  -e LICENSE_ENABLED=false \
  -e LICENSE_DEV_MODE=true \
  backend python scripts/bootstrap_deployment.py
docker compose up -d
```

数据库初始化由一次性的临时 backend 容器执行，完成后自动删除；Compose 中没有常驻或退出态的 `db-init` 服务。已有数据库只允许 Alembic 升级，真正空库才会建立当前 ORM 基线并写入 revision。后端和 Worker 启动时只校验物理 Schema，不自动补列或吞掉漂移错误。

本地 Docker 开发栈中的后端、Worker 和两个前端均使用稳定运行镜像，源码修改后需要重启或重建对应服务。主前端默认入口为 `http://localhost:3410`，可通过 `FRONTEND_HOST_PORT` 修改宿主机端口；只发布一个端口，避免 Windows/Hyper-V 保留端口导致整个前端容器启动失败。

生产部署使用 `deploy/docker-compose.yml` 的不可变镜像，不启用热重载。

API 文档：

- http://localhost:8080/docs
- http://localhost:8080/redoc

## 配置

大模型配置由系统设置模块管理，运行时通过 `services/model_gateway.py` 和 `services/llm_service.py` 读取数据库中的系统设置配置。

系统只区分三类模型：

- 通用大模型
- 轻量模型：用于 LLM 结构化、标题生成、关系名生成等短任务；未配置时使用通用大模型。
- 向量嵌入模型

不要在业务代码、环境变量或部署脚本中新增 provider profile 或写死模型厂商。

## 测试

```bash
cd backend
pytest tests/ -v
python -m compileall -q app services
```
