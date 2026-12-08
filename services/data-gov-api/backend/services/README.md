# Services 层

| 项目 | 内容 |
|------|------|
| **职责** | 承载所有业务逻辑，是系统的核心服务层。API 路由不得直接调用 ORM，必须经由 Services 层 |
| **分层位置** | Agent 层 ↕ 数据库 / 外部服务 |
| **设计原则** | 单例模式导出全局实例；统一错误处理（ServiceError + 错误码）；异步优先（async/await） |

---

## 模块结构

```
backend/services/
├── connector_manager.py          # 多数据源连接管理器
├── connector_service.py          # 连接器统一入口（封装 ConnectorManager）
├── ontology_service.py           # 本体建模服务
├── tools/adapters/data_mapping.py # 映射上下文与可执行映射规则样例试跑工具适配器
├── application_service.py         # 数据同步历史、批次和插件代理服务
├── knowledge_extraction_service.py  # LLM 知识提取服务
├── notification_service.py        # 通知服务（兼容层）
├── cdc_service.py                 # CDC 增量同步服务
├── quality_assessment_service.py   # 数据质量评估服务
├── schema_drift_detector.py        # Schema 变更检测服务
├── file_storage.py               # 文件存储服务
├── file_parser.py                # Excel/CSV 文件解析
├── llm_service.py                # 统一大模型调用服务
├── evolution_service.py           # 自我进化服务
├── ../app/services/mapping_rule_canvas_service.py # 映射画布、规则版本、可执行映射规则 与真实样例试跑
├── __init__.py                    # 导出 notification_service / event_bus / ...
│
├── connectors/                    # 数据源连接器
│   ├── __init__.py               # BaseConnector, ConnectorManager, connector_manager
│   ├── base.py                    # BaseConnector 抽象基类
│   ├── polardb.py                 # PolarDB 连接器
│   ├── excel.py                   # Excel 连接器
│   └── csv.py                     # CSV 连接器
│
├── memory/                        # 记忆存储与检索
│   ├── __init__.py               # PersistentMemoryStore, MultiDimensionMemoryRetriever, Embedder
│   ├── persistent_store.py        # PersistentMemoryStore: memories 表治理事实源 + LangGraph store 镜像
│   ├── multi_dimension_retriever.py # MultiDimensionMemoryRetriever: 五维记忆检索
│   └── embedder.py               # Embedder: 统一系统设置驱动的向量化嵌入
│
├── notifications/                 # 通知系统
│   ├── __init__.py               # NotificationService, EventType, event_bus
│   ├── notification_service.py   # 高级通知服务（兼容层）
│   ├── event_bus.py              # 事件总线（发布/订阅）
│   ├── event_publisher.py        # 事件发布器
│   ├── worker.py                 # 通知 Worker（异步发送）
│   └── channels/                 # 通知渠道
│       ├── __init__.py
│       ├── base.py               # NotificationChannel 抽象基类
│       ├── email.py              # 邮件渠道
│       ├── in_app.py             # 应用内通知渠道
│       └── wecom.py              # 企业微信渠道
│
├── rules/                        # 规则引擎
│   ├── __init__.py
│   ├── engine.py                 # 规则引擎
│   ├── registry.py               # 规则注册表
│   └── dsl.py                    # 规则 DSL 解析
│
└── tools/                        # 平台确定性工具适配器
```

---

## 对外暴露的接口（全局实例）

| 实例 | 类型 | 文件 |
|------|------|------|
| `connector_manager` | `ConnectorManager` | `connectors/__init__.py` |
| `ontology_service` | `OntologyService` | `ontology_service.py` |
| `mapping_rule_canvas_service` | `MappingRuleCanvasService` | `../app/services/mapping_rule_canvas_service.py` |
| `application_service` | `ApplicationService` | `application_service.py` |
| `knowledge_extraction_service` | `KnowledgeExtractionService` | `knowledge_extraction_service.py` |
| `notification_service` | `NotificationService` | `notifications/__init__.py` |
| `cdc_service` | `CDCService` | `cdc_service.py` |
| `data_quality_service` | `DataQualityAssessmentService` | `quality_assessment_service.py` |
| `schema_drift_detector` | `SchemaDriftDetector` | `schema_drift_detector.py` |
| `file_storage` | `FileStorage` | `file_storage.py` |
| `event_bus` | `EventBus` | `notifications/event_bus.py` |
| `persistent_memory_store` | `PersistentMemoryStore` | `memory/persistent_store.py` |
| `MultiDimensionMemoryRetriever` | `MultiDimensionMemoryRetriever` | `memory/multi_dimension_retriever.py` |
| `create_embedder()` | 函数 → `Embedder` | `memory/embedder.py` |

### 核心方法速查

#### OntologyService

| 方法 | 说明 |
|------|------|
| `generate_ontology(project_id, datasource_ids)` | 异步生成本体模型 |
| `get_generation_status(task_id)` | 获取生成状态和进度 |
| `assess_quality(model_id)` | 评估本体质量（5 级评分） |
| `sendOntologyMessage(...)` | 本体建模场景对话通过统一 AI Runtime 执行 |
| `publish_model(model_id, version_comment)` | 发布本体模型（新版本） |

#### MappingRuleCanvasService

| 方法 | 说明 |
|------|------|
| `save_rule_canvas(...)` | 持久化结构化映射画布并生成规则版本 |
| `compile_rule_canvas_ir(...)` | 编译唯一 可执行映射规则 |
| `validate_rule_canvas(...)` | 校验画布和执行契约 |
| `validate_rule_canvas_with_llm_structuring_samples(...)` | 对当前规则版本执行真实样例试跑 |

#### ConnectorManager

| 方法 | 说明 |
|------|------|
| `register_connector(connector_type, connector_class)` | 注册连接器 |
| `test_connection(connector_type, config)` | 测试连接 |
| `fetch_schemas(connector_id)` / `fetch_schema(connector_id, table_name)` | 获取表结构 |
| `preview_data(connector_id, table_name, limit, offset)` | 预览数据 |

#### KnowledgeExtractionService

| 方法 | 说明 |
|------|------|
| `extract_from_document(project_id, file_path)` | 从文档提取知识 |
| `extract_from_schema(project_id, datasource_id, table_names)` | 从数据库 Schema 提取知识 |
| `merge_knowledge(project_id, extraction_id)` | 合并到项目知识库 |
| `search_knowledge(project_id, query, top_k)` | RAG 语义检索 |

---

## 依赖的其他模块

| 被依赖模块 | 依赖来源 | 用途 |
|-----------|---------|------|
| `backend/app/models/*.py` | 所有服务 | ORM 模型访问 |
| `backend/app/schemas/*.py` | 所有服务 | Pydantic 请求/响应模型 |
| `backend/utils/llm/` | 统一模型传输层 | 统一 OpenAI-compatible 传输客户端，配置来自系统设置 |
| `backend/app/logging.py` | 所有服务 | 日志（`get_logger()`） |
| `backend/app/config.py` | 所有服务 | 配置读取 |
| `httpx` | KnowledgeExtraction / HTTP API Source Runtime | HTTP 请求 |
| `pandas` | FileParser | 数据解析 |
| `aiofiles` | FileStorage | 异步文件操作 |
| `sqlalchemy` | 所有涉及数据库的服务 | ORM |

**禁止**：Services 层之间不得有循环依赖。

---

## 测试文件

| 测试文件 | 覆盖内容 |
|---------|---------|
| `backend/tests/unit/test_connectors.py` | 连接器单元测试（PolarDB / Excel / CSV） |
| `backend/tests/unit/test_llm_clients.py` | LLM 客户端单元测试 |
| `backend/tests/test_e2e_flow.py` | 端到端流程测试（含 Services 层集成） |
| `backend/tests/conftest.py` | pytest fixture（事件循环、DB Session 等） |

---

## 相关文档

- 接口契约定义：`backend/services/interface.md`
- 数据模型设计：`PRD/数据模型设计.md`
- 后端服务实现：`PRD/后端服务实现.md`
- 详细架构设计：`PRD/智能数据治理平台_技术架构方案_v2.md`
