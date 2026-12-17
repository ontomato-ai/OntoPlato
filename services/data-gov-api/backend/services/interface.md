# Services 层接口定义

| 版本 | 日期 | 维护人 |
| --- | --- | --- |
| v1.1 | 2026-04-22 | 技术团队 |

---

## 0. 规范参考

本文档应与以下规范配合使用：

- **AI Harness 架构事实源**：`docs/ai-harness-redesign/README.md`
- **前端规范**：`frontend/src/api/STANDARDS.md` — 前端 API 封装规范
- **AI Runtime 接口**：`backend/services/ai_runtime/` — 统一 Harness Runtime、DeepAgentsKernel、ToolGateway 和事件投影

---

## 1. 概述

Services 层是业务逻辑的核心层，所有 API 路由必须通过 Services 层访问数据，不得直接调用 ORM。

Services 层通过 `backend/app/models/` 的 SQLAlchemy 模型访问数据库。

**命名规范**：
- 公开方法：snake_case（如 `generate_ontology`、`get_rules`）
- 私有方法：`_` 前缀（如 `_validate_input`）
- 类名：PascalCase（如 `OntologyService`）

## 2. 服务清单

| 服务 | 文件 | 类名 | 状态 |
| --- | --- | --- | --- |
| 连接管理器 | `connector_manager.py` | `ConnectorManager` | 正常 |
| 本体服务 | `ontology_service.py` | `OntologyService` | 进行中 |
| 映射规则画布 | `app/services/mapping_rule_canvas_service.py` | `MappingRuleCanvasService` | 正常 |
| 数据应用服务 | `application_service.py` | `ApplicationService` | 进行中 |
| 知识提取服务 | `knowledge_extraction_service.py` | `KnowledgeExtractionService` | 进行中 |
| 通知服务 | `notification_service.py` | `NotificationService` | 正常 |
| CDC 服务 | `cdc_service.py` | `CDCService` | 缺失 |
| 质量评估服务 | `quality_assessment_service.py` | `DataQualityAssessmentService` | 进行中 |
| Schema 变更检测 | `schema_drift_detector.py` | `SchemaDriftDetector` | 缺失 |
| 文件存储 | `file_storage.py` | `FileStorage` | 进行中 |
| 文件解析 | `file_parser.py` | `FileParser` | 进行中 |
| 记忆存储 | `memory/persistent_store.py` | `PersistentMemoryStore` | 正常 |
| 记忆检索 | `memory/multi_dimension_retriever.py` | `MultiDimensionMemoryRetriever` | 正常 |

## 3. 核心接口契约

### 3.1 OntologyService

```python
# 路径：backend/services/ontology_service.py

class OntologyService:
    """本体服务"""

    def __init__(self, db: AsyncSession):
        """必须显式注入 db 依赖"""
        self.db = db

    async def generate_ontology(
        self,
        project_id: int,
        datasource_ids: List[int],
        user_id: int,
        options: Optional[Dict] = None,
    ) -> OntologyGenerationResult:
        """
        生成本体模型（异步）。

        Args:
            project_id: 项目 ID
            datasource_ids: 数据源 ID 列表
            user_id: 用户 ID
            options: 可选配置（confidence_threshold 等）

        Returns:
            OntologyGenerationResult:
                task_id: str
                status: "running" | "completed" | "failed"
                message: str

        Raises:
            NotFoundException: 项目不存在
            BadRequestException: 参数无效
        """

    async def get_generation_status(
        self,
        task_id: str,
    ) -> OntologyTaskStatus:
        """
        获取生成状态。

        Returns:
            OntologyTaskStatus:
                task_id: str
                status: "pending" | "running" | "completed" | "failed"
                progress: int  # 0-100
                result: Optional[OntologyModel]
                error: Optional[str]
        """

    async def assess_quality(
        self,
        model_id: int,
        user_id: int,
    ) -> QualityAssessmentResult:
        """
        评估本体质量。

        Returns:
            QualityAssessmentResult:
                overall_score: float  # 0-100
                level: "EXCELLENT" | "GOOD" | "ACCEPTABLE" | "POOR" | "CRITICAL"
                checks: List[CheckResult]  # 12 条原则的检查结果
                issues: List[Issue]       # 发现的问题
                suggestions: List[str]   # 改进建议
        """

    async def publish_model(
        self,
        model_id: int,
        version_comment: str,
        user_id: int,
    ) -> OntologyModel:
        """发布本体模型（生成新版本）"""
```

### 3.2 ConnectorManager

```python
# 路径：backend/services/connector_manager.py

class ConnectorManager:
    """多数据源连接管理器"""

    def register_connector(
        self,
        connector_type: str,
        connector_class: Type[BaseConnector],
    ) -> None:
        """注册连接器"""

    async def test_connection(
        self,
        connector_type: str,
        config: Dict[str, Any],
    ) -> ConnectionTestResult:
        """
        测试连接。

        Returns:
            ConnectionTestResult:
                success: bool
                message: str
                server_version: Optional[str]
                database_size: Optional[str]
        """

    async def fetch_schemas(
        self,
        connector_id: str,
    ) -> List[TableSchema]:
        """获取所有表结构"""

    async def fetch_schema(
        self,
        connector_id: str,
        table_name: str,
    ) -> TableSchema:
        """获取单表结构"""

    async def preview_data(
        self,
        connector_id: str,
        table_name: str,
        limit: int = 100,
        offset: int = 0,
    ) -> DataPreviewResult:
        """
        预览数据。

        Returns:
            DataPreviewResult:
                columns: List[str]
                rows: List[List[Any]]
                total_rows: int
                returned_rows: int
        """
```

### 3.4 KnowledgeExtractionService

```python
# 路径：backend/services/knowledge_extraction_service.py

class KnowledgeExtractionService:
    """知识提取服务"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def extract_from_document(
        self,
        project_id: int,
        user_id: int,
        file_path: str,
        options: Optional[Dict] = None,
    ) -> ExtractionResult:
        """
        从文档提取知识。

        Returns:
            ExtractionResult:
                task_id: str
                status: "running" | "completed" | "failed"
                extracted: ExtractionData
        """

    async def extract_from_schema(
        self,
        project_id: int,
        user_id: int,
        datasource_id: int,
        table_names: List[str],
    ) -> ExtractionResult:
        """从数据库 Schema 提取知识"""

    async def merge_knowledge(
        self,
        project_id: int,
        user_id: int,
        extraction_id: str,
    ) -> MergeResult:
        """
        合并知识到项目知识库。

        Returns:
            MergeResult:
                merged_count: int
                updated_count: int
                conflicts: List[Conflict]
        """

    async def search_knowledge(
        self,
        project_id: int,
        query: str,
        top_k: int = 5,
        filters: Optional[Dict] = None,
    ) -> List[KnowledgeMatch]:
        """RAG 语义检索"""
```

### 3.6 NotificationService

```python
# 路径：backend/services/notification_service.py

class NotificationService:
    """通知服务"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def send_to_user(
        self,
        user_id: int,
        notification_type: str,  # "task" | "system" | "warning"
        title: str,
        content: str,
        metadata: Optional[Dict] = None,
    ) -> Notification:
        """发送给单个用户"""

    async def send_to_project(
        self,
        project_id: int,
        notification_type: str,
        title: str,
        content: str,
        exclude_user_ids: Optional[List[int]] = None,
    ) -> int:
        """
        发送给项目所有成员。

        Returns:
            发送数量
        """

    async def get_unread_count(self, user_id: int) -> int:
        """获取未读数量"""
```

## 4. 依赖约束

```
Services 层依赖：
  services/*.py     → backend/app/models/*.py (ORM 模型)
  services/*.py     → backend/app/schemas/*.py (Pydantic Schema)
  services/*.py     → backend/utils/llm/ (LLM 客户端)
  services/*.py     → backend/services/connector_manager.py

Services 层被依赖：
  backend/app/api/  → services/*.py（API 路由不能直接调 ORM）
  backend/services/ai_runtime/ → services/*.py

禁止：
  backend/app/api/  不能直接 import backend/app/models/
  services 层之间不能有循环依赖
  services 层不能直接 import backend/app/api/
```

## 5. 通用错误处理

Services 层所有方法遵循统一的错误处理：

```python
class ServiceError(Exception):
    """服务层通用异常"""
    code: str        # 错误码，如 "ONTOLOGY_001"
    message: str     # 可读消息
    details: Optional[Dict] = None

# 错误码定义（来自 API 规范 §5）
SERVICE_ERRORS = {
    "AUTH_001": "用户名或密码错误",
    "AUTH_002": "Token 已过期",
    "PROJECT_001": "项目不存在",
    "PROJECT_002": "无权访问该项目",
    "DATASOURCE_001": "数据源连接失败",
    "ONTOLOGY_001": "本体生成失败",
    "MAPPING_RULE_001": "映射规则无效",
    "M3_001": "M3 连接失败",
    "LLM_001": "LLM 连接失败",
    "KNO_001": "知识提取失败",
    "NTF_001": "通知发送失败",
}
```

所有业务异常必须在 API 层被捕获并转换为 HTTP 响应，Services 层不得返回错误字典：

```python
# ✅ 正确：抛出异常
async def get_project(self, project_id: int) -> Project:
    if not found:
        raise NotFoundException("Project", project_id)
    return project

# ❌ 禁止：返回错误字典
async def get_project(self, project_id: int) -> Dict:
    if not found:
        return {"error": "not found", "code": 404}
```

---

## 6. AI 资产治理服务（新口径）

### 6.1 PersistentMemoryStore / MultiDimensionMemoryRetriever

**五维资产治理对应**：
- **长期治理三层**：`system` / `project` / `user`
- **运行时扩展**：`session`（会话工作记忆）/ `case`（成功/失败案例）

**关键变更**：
- `memories` 表是治理记忆事实源。
- `PersistentMemoryStore` 负责写入、更新、删除、归档，并同步镜像到 LangGraph runtime store。
- `MultiDimensionMemoryRetriever` 负责从 `MemoryModel`、会话消息、成功案例、失败经验检索五维记忆。
- DeepAgents 每轮通过 `/memory/AGENTS.md` memory source 消费上下文组装后的记忆快照。
- 检索优先级：`session > project > authorized_user > system > case`

```python
# 路径：backend/services/memory/persistent_store.py

class MemoryDimension(Enum):
    """记忆维度（五维）"""
    SYSTEM = "system"      # 系统级知识、规则、成功案例
    USER = "user"          # 用户偏好、历史交互
    PROJECT = "project"    # 项目级上下文、决策历史
    SESSION = "session"    # 会话工作记忆（运行时扩展）
    CASE = "case"          # 成功/失败案例沉淀（运行时扩展）

class PersistentMemoryStore:
    async def store(
        self,
        dimension: MemoryDimension,
        memory_type: MemoryType,
        content: str,
        user_id: Optional[int] = None,
        project_id: Optional[int] = None,
        session_id: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        **kwargs
    ) -> str:
        """存储治理记忆，返回 memory_id，并同步 LangGraph runtime store。"""
```

```python
# 路径：backend/services/memory/multi_dimension_retriever.py

class MultiDimensionMemoryRetriever:
    async def search(
        self,
        query_text: str,
        dimensions: Optional[List[MemoryDimension]] = None,
        memory_types: Optional[List[MemoryType]] = None,
        project_id: Optional[int] = None,
        user_id: Optional[int] = None,
        session_id: Optional[str] = None,
        **kwargs
    ) -> List[MemorySearchResult]:
        """检索记忆
        
        默认检索优先级（总纲口径）：
        session > project > authorized_user > system > case
        
        调用方显式传入 project_id/user_id/session_id，检索器不读取旧内存态 store。
        """
```

### 6.2 RuleEngine / RuleRegistry

**五维资产治理对应**：
- **Rule 收口为两层**：`system` / `project`
- **user 仅作软偏好**，不在规则引擎建模

**关键变更**：
- DB 字段名保留 `dimension`，对外 DTO 使用 `scope`
- 新增 `scope_ref_id` 字段（project 时为项目 ID）
- 新增 `domain` 字段用于规则领域分类（如 `ontology_modeling` / `mapping_rule_design`）
- 规则类型收口为：`hard` / `soft` / `gate`

```python
# 路径：backend/services/rules/engine.py

class RuleEngine:
    async def evaluate(
        self,
        context: RuleContext,
        rules: Optional[List[Rule]] = None,
        rule_ids: Optional[List[str]] = None,
    ) -> List[RuleResult]:
        """评估规则
        
        规则选择逻辑：
        - 如果 context.project_id 存在，使用 project 维度规则
        - 否则使用 system 维度规则
        - 不再处理 user 维度（user 仅作软偏好附加）
        """
```

### 6.3 Skill 资产分层

**五维资产治理对应**：
- **运行时 Skill 来源**：`builtin` / `system_published` / `project_published`
- **用户级 Skill**：暂不进入运行时，只作为未来草稿/偏好层

**关键变更**：
- 内建 Skill 位于 `backend/skills/<skill_key>/`
- 系统发布 Skill 位于 `storage/0/skills/<skill_key>/`
- 项目发布 Skill 位于 `storage/<project_id>/skills/<skill_key>/`
- Skill 文件资产是事实源，数据库只做治理索引和覆盖记录

```python
class SkillScaffoldService:
    def create_skill(..., scope: str = "system", project_id: int | None = None) -> dict:
        """创建系统级或项目级 Skill 包。"""

    def import_skill_bytes(..., project_id: int | None) -> dict:
        """导入系统级或项目级 Skill 包。"""

    def list_skills(project_id: int | None = None, include_system: bool = True) -> list[dict]:
        """返回系统级与当前项目级 Skill。"""
```

---

*接口文档路径：`backend/services/interface.md`*
