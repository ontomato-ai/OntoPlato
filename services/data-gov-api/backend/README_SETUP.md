# 智能数据治理平台 - 后端快速启动

## 前置要求

- Python 3.10+
- PostgreSQL 14+，建议启用 pgvector
- Redis 7+
- Node.js 18+，用于前端

## 后端启动

```bash
cd backend
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8080
```

Docker 基础环境：

```bash
cd backend
docker-compose up -d postgres redis
```

完整 Docker：

```bash
cd backend
docker-compose up -d
```

## 大模型配置

系统设置模块负责维护模型配置。运行时代码通过 `services/model_gateway.py` 和 `services/llm_service.py` 读取数据库中的系统设置配置。

只保留三类场景：

- 通用大模型：AI 工作台、知识提取、本体建模、数据质量诊断、总结等。
- 轻量模型：LLM 结构化、标题生成、关系名生成等轻量调用；未配置时使用通用大模型。
- 向量嵌入模型：知识库索引、语义检索、记忆检索等。

不要在代码、环境变量或部署文档中新增 DeepSeek/Kimi/OpenAI 等固定 profile。客户内网部署时，通过系统设置维护通用、轻量或向量嵌入模型即可。

## AI 工作台测试

1. 启动后端和前端。
2. 登录系统。
3. 打开任意项目页面。
4. 在 AI 工作台发送自然语言请求或上传附件。
5. 后端应进入 `/api/v1/ai/conversations/*` 统一 Harness Agent 链路。

所有页面按钮和模块入口也应进入统一 Harness Agent，不走独立工作流或旧执行器。

## 常见检查

```bash
python -m compileall -q app services
pytest tests/ -v
```

如果 AI 回复异常，优先检查：

- 系统设置中的通用大模型是否可用。
- 嵌入模型配置是否返回合法 JSON。
- Skill/Tool 包是否存在 `SKILL.md` / `TOOL.md` 与 schema。
- 当前会话、附件、文件、记忆是否带有正确项目归属。
