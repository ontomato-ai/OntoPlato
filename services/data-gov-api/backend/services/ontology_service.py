"""本体建模服务 - 一键智能建模"""
import asyncio
import uuid
import json
from typing import List, Dict, Any, Optional
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.models import (
    DataSource,
    TableSchema,
    OntologyModel,
    ModelingTask,
    KnowledgeObject,
    KnowledgeRelation,
    KnowledgeTerm,
    KnowledgeRule,
    ArtifactBundle,
    ConfirmedLogicalTable
)
from app.models.knowledge_v2 import KnowledgeSource
from app.log_config import get_logger
from services.ai_runtime.ontology_evidence_context import _collect_document_knowledge_items

logger = get_logger(__name__)


def _concise_relation_alias(value: Any) -> str:
    """关系中文语义名必须是短谓语，不能用描述、理由等长文本兜底。"""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or len(text) > 20:
        return ""
    if any(mark in text for mark in ("。", "，", "；", "\n", "：", ":")):
        return ""
    return text


def _is_document_source(datasource: DataSource) -> bool:
    config = datasource.config or {}
    capabilities = config.get("capabilities") if isinstance(config.get("capabilities"), dict) else {}
    return (
        str(datasource.type or "").lower() == "document_source"
        or config.get("storage_mode") == "document"
        or bool(capabilities.get("has_document_chunks"))
    )


class OntologyService:
    """本体建模服务"""
    
    # 后台任务引用，防止 GC
    _background_tasks: Dict[str, asyncio.Task] = {}

    async def generate_ontology(
        self,
        project_id: int,
        datasource_ids: List[int],
        config: Dict[str, Any],
        db: AsyncSession
    ) -> ModelingTask:
        """创建旧建模任务记录并明确终止。"""
        task_id = f"ont_{uuid.uuid4().hex[:12]}"

        # Create task record
        task = ModelingTask(
            task_id=task_id,
            project_id=project_id,
            status="pending",
            progress=0,
            current_step="等待调度",
            passed_principles=[],
            failed_principles=[],
            iterations=0,
        )
        db.add(task)
        await db.commit()
        await db.refresh(task)

        task.status = "failed"
        task.error_message = "旧本体建模任务 API 已移除，请通过 AI 工作台 Harness 主链路发起建模。"
        task.completed_at = datetime.now()
        await db.commit()
        await db.refresh(task)

        return task

    async def _run_modeling_pipeline_with_ai(
        self,
        task_id: str,
        project_id: int,
        datasource_ids: List[int],
        config: Dict[str, Any],
    ):
        """旧本体建模降级流水线已移除。"""
        raise RuntimeError("旧本体建模降级流水线已移除，请通过 AI 工作台 Harness 主链路发起建模。")
    async def _run_modeling_pipeline(
        self,
        task_id: str,
        project_id: int,
        datasource_ids: List[int],
        config: Dict[str, Any],
    ):
        """后台建模流水线"""
        from app.database import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            try:
                # Update task to running
                task = await self._get_task_by_task_id(db, task_id)
                if not task:
                    return
                task.status = "running"
                task.started_at = datetime.now()
                await db.commit()

                # Step 1: Fetch schemas from all datasources (0-20%)
                await self._update_task_progress(db, task_id, 5, "连接数据源")

                all_schemas = []
                source_analysis_context = config.get("source_analysis_context") or {}
                document_evidence_context = source_analysis_context.get("document_evidence") or {}
                for ds_id in datasource_ids:
                    result = await db.execute(
                        select(DataSource).where(
                            DataSource.id == ds_id,
                            DataSource.project_id == project_id
                        )
                    )
                    datasource = result.scalar_one_or_none()
                    if not datasource:
                        continue

                    if _is_document_source(datasource):
                        logger.info(
                            "Datasource %s is document_source; skip legacy structured connector schema fetch",
                            ds_id,
                        )
                        continue

                    try:
                        from services.connector_manager import connector_manager
                        connector = connector_manager.get_connector(datasource.type, datasource.config)
                        await connector.connect()
                        schemas = await connector.fetch_schemas()
                        await connector.close()

                        for schema in schemas:
                            schema_dict = {
                                "table_name": schema["table_name"] if isinstance(schema, dict) else schema.table_name,
                                "comment": schema.get("comment", "") if isinstance(schema, dict) else getattr(schema, "comment", ""),
                                "columns": schema.get("columns", []) if isinstance(schema, dict) else getattr(schema, "columns", []),
                                "foreign_keys": schema.get("foreign_keys", []) if isinstance(schema, dict) else getattr(schema, "foreign_keys", []),
                            }
                            all_schemas.append(schema_dict)
                    except Exception as e:
                        logger.warning(f"Failed to fetch schema from datasource {ds_id}: {e}")
                        continue

                await self._update_task_progress(db, task_id, 20, "分析源数据结构")

                has_document_evidence = bool((document_evidence_context.get("documents") or []))
                if not all_schemas and not has_document_evidence:
                    await self._fail_task(db, task_id, "未找到任何表结构或文档依据，请确保数据源已解析")
                    return

                # Step 2: LLM-powered entity and relationship inference (20-60%)
                await self._update_task_progress(db, task_id, 25, "AI 分析业务语义")

                classes, relationships, quality_score, passed_p, failed_p = await self._llm_generate_ontology(
                    db, all_schemas, config
                )

                await self._update_task_progress(db, task_id, 50, "建立关系映射")

                # Step 3: Apply 12-principle validator (60-80%)
                passed_ids = [p["id"] for p in passed_p]
                failed_ids = failed_p
                await self._update_task_progress(db, task_id, 65, "验证本体质量")

                # Step 4: Save ontology to DB (80-95%)
                await self._update_task_progress(db, task_id, 75, "保存本体模型")

                # 从 classes 的 domain 字段自动生成 domains 列表
                domain_colors = ['#4f46e5', '#0891b2', '#059669', '#d97706', '#dc2626', '#7c3aed', '#0d9488', '#be185d']
                seen_domains2 = {}
                for cls in classes:
                    d = cls.get('domain', '') or ''
                    if d and d not in seen_domains2:
                        idx = len(seen_domains2)
                        seen_domains2[d] = {
                            "id": f"domain_{idx}",
                            "name": d,
                            "color": domain_colors[idx % len(domain_colors)]
                        }
                        cls['domain'] = seen_domains2[d]['id']
                    elif d:
                        cls['domain'] = seen_domains2[d]['id']
                domains_list2 = list(seen_domains2.values())

                model_json = {
                    "classes": classes,
                    "relationships": relationships,
                    "domains": domains_list2,
                    "metadata": {
                        "source_tables": len(all_schemas),
                        "source_datasources": datasource_ids,
                        "generated_by": "OntologyModelingAgent",
                        "version": "1.0",
                        "llm_quality_score": quality_score,
                    }
                }

                ontology = OntologyModel(
                    project_id=project_id,
                    namespace=f"ns_{project_id}_{datetime.now().strftime('%Y%m%d%H%M%S')}",
                    model_json=model_json,
                    version="v1.0",
                    status="draft",
                    confidence=int(quality_score)
                )
                db.add(ontology)
                await db.commit()
                await db.refresh(ontology)

                # Update task with ontology_id and results
                task = await self._get_task_by_task_id(db, task_id)
                if task:
                    task.ontology_id = ontology.id
                    task.progress = 95
                    task.current_step = "完成保存"
                    await db.commit()

                # Step 5: Complete (95-100%)
                await self._update_task_progress(db, task_id, 100, "建模完成")
                task = await self._get_task_by_task_id(db, task_id)
                if task:
                    task.status = "completed"
                    task.quality_score = quality_score
                    task.quality_level = "good" if quality_score >= 70 else ("excellent" if quality_score >= 90 else "acceptable")
                    task.passed_principles = passed_ids
                    task.failed_principles = failed_ids
                    task.iterations = 1
                    task.completed_at = datetime.now()
                    await db.commit()
                    
                logger.info(f"Modeling task {task_id} completed successfully, generated {len(classes)} classes")

            except Exception as e:
                logger.error(f"Modeling task {task_id} failed: {e}", exc_info=True)
                async with AsyncSessionLocal() as error_db:
                    await self._fail_task(error_db, task_id, str(e))

    async def _llm_generate_ontology(
        self,
        db: AsyncSession,
        schemas: List[Dict[str, Any]],
        config: Dict[str, Any],
    ) -> tuple:
        """旧任务 API 不再执行内嵌 LLM 链，只保留确定性占位结果。"""
        classes, relationships = self._fallback_generate(schemas)
        quality_score = 35.0
        passed = [{"id": "P07", "name": "关系显式化"}]
        failed = [
            {"id": "P03", "name": "无双向关系", "issues": ["旧任务 API 已移除"]},
            {"id": "P11", "name": "别名唯一", "issues": ["旧任务 API 已移除"]},
        ]
        return classes, relationships, quality_score, passed, failed

    def _to_percentage_score(self, score: Any) -> float:
        """将软节点评分统一归一到百分制。"""
        if not isinstance(score, (int, float)):
            return 50.0
        if score <= 1:
            return round(score * 100, 2)
        return float(score)

    def _merge_properties(self, classes: List[Dict[str, Any]], props_data: Dict[str, Any]) -> List[Dict[str, Any]]:
        """将属性定义节点的输出合并回类定义。"""
        classes_by_name: Dict[str, Dict[str, Any]] = {
            str(item.get("class_name", "")).strip(): dict(item)
            for item in classes
            if item.get("class_name")
        }
        for cls_data in props_data.get("classes", []) or []:
            name = str(cls_data.get("class_name", "")).strip()
            if name and name in classes_by_name:
                classes_by_name[name]["properties"] = list(cls_data.get("properties", []) or [])
        return list(classes_by_name.values())

    def _normalize_classes(self, classes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """统一类定义字段，兼容 attributes/properties 两套口径。"""
        normalized: List[Dict[str, Any]] = []
        for item in classes:
            class_name = str(item.get("class_name", "")).strip()
            if not class_name:
                continue
            properties = list(item.get("properties", []) or item.get("attributes", []) or [])
            class_alias = item.get("class_alias") or item.get("alias") or class_name
            normalized.append(
                {
                    **item,
                    "class_name": class_name,
                    "class_alias": class_alias,
                    "properties": properties,
                    "attributes": properties,
                    "domain": item.get("domain", "") or "",
                    "semantic_layer": item.get("semantic_layer", "") or "",
                    "description": item.get("description", "") or item.get("table_name", "") or class_name,
                }
            )
        return normalized

    def _normalize_relationships(self, relationships: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """统一关系字段，兼容 name/Name/edge_name 口径。"""
        normalized: List[Dict[str, Any]] = []
        for item in relationships or []:
            relation_name = (
                item.get("edge_name")
                or item.get("name")
                or item.get("Name")
                or item.get("relation_name")
                or ""
            )
            from_class = item.get("from_class")
            to_class = item.get("to_class")
            if not relation_name or not from_class or not to_class:
                continue
            edge_alias = _concise_relation_alias(item.get("edge_alias") or item.get("relation_alias") or item.get("showName")) or relation_name
            normalized.append(
                {
                    **item,
                    "edge_name": relation_name,
                    "edge_alias": edge_alias,
                    "name": relation_name,
                    "from_class": from_class,
                    "to_class": to_class,
                    "description": item.get("description", "") or relation_name,
                }
            )
        return normalized

    def _fallback_generate(self, schemas: List[Dict[str, Any]]) -> tuple:
        """Fallback: basic schema → class mapping without LLM"""
        classes = []
        relationships = []
        seen_rels = set()

        type_map = {
            "int": "int", "bigint": "int", "smallint": "int",
            "varchar": "string", "text": "string", "char": "string",
            "decimal": "float", "numeric": "float", "float": "float", "double": "float",
            "date": "date", "datetime": "datetime", "timestamp": "datetime",
            "boolean": "boolean", "bool": "boolean",
        }

        for schema in schemas:
            table_name = schema.get("table_name", "")
            cols = schema.get("columns", [])
            fks = schema.get("foreign_keys", [])

            # Build class_name
            words = table_name.replace("_", " ").replace("-", " ").split()
            if words:
                class_name = words[0].capitalize() + "".join(w.capitalize() for w in words[1:])
            else:
                class_name = table_name

            # Build attributes
            attributes = []
            pk_col = None
            for col in cols:
                col_name = col.get("name", "")
                sql_type = col.get("type", "string").lower()
                mapped_type = "string"
                for t, m in type_map.items():
                    if t in sql_type:
                        mapped_type = m
                        break

                is_pk = col.get("primary_key", False)
                is_fk = any(fk.get("column") == col_name for fk in fks)

                attr = {
                    "name": col_name,
                    "alias": col.get("comment", "") or col_name,
                    "type": mapped_type,
                    "description": col.get("comment", ""),
                    "nullable": col.get("nullable", True),
                    "is_primary_key": is_pk,
                    "is_foreign_key": is_fk,
                }
                attributes.append(attr)
                if is_pk:
                    pk_col = col_name

            # Build class
            cls = {
                "class_name": class_name,
                "class_alias": schema.get("comment", "") or class_name,
                "domain": "",
                "semantic_layer": "",
                "description": schema.get("comment", ""),
                "properties": attributes,
                "attributes": attributes,
                "ai_confidence": 50,
            }
            classes.append(cls)

            # Build relationships from FKs
            for fk in fks:
                from_cls = self._to_class_name(fk.get("referenced_table", ""))
                to_cls = class_name
                rel_key = tuple(sorted([from_cls, to_cls]))

                if rel_key not in seen_rels:
                    seen_rels.add(rel_key)
                    rel = {
                        "edge_name": f"has{to_cls}",
                        "from_class": from_cls,
                        "to_class": to_cls,
                        "description": f"{fk.get('column')} → {fk.get('referenced_table')}.{fk.get('referenced_column')}",
                    }
                    relationships.append(rel)

        return classes, relationships

    def _to_class_name(self, table_name: str) -> str:
        """Convert table name to PascalCase class name"""
        words = table_name.replace("_", " ").replace("-", " ").split()
        if not words:
            return table_name
        return words[0].capitalize() + "".join(w.capitalize() for w in words[1:])

    async def _get_task_by_task_id(self, db: AsyncSession, task_id: str) -> Optional[ModelingTask]:
        result = await db.execute(
            select(ModelingTask).where(ModelingTask.task_id == task_id)
        )
        return result.scalar_one_or_none()

    async def _update_task_progress(
        self, db: AsyncSession, task_id: str, progress: int, step: str
    ):
        task = await self._get_task_by_task_id(db, task_id)
        if task:
            task.progress = progress
            task.current_step = step
            await db.commit()

    async def _fail_task(self, db: AsyncSession, task_id: str, error: str):
        task = await self._get_task_by_task_id(db, task_id)
        if task:
            task.status = "failed"
            task.error_message = error
            task.progress = max(task.progress or 0, 90)
            task.completed_at = datetime.now()
            await db.commit()

    async def list_modeling_tasks(self, project_id: int, db: AsyncSession) -> List[Dict[str, Any]]:
        """列出项目的所有建模任务（按创建时间倒序）"""
        result = await db.execute(
            select(ModelingTask)
            .where(ModelingTask.project_id == project_id)
            .order_by(ModelingTask.created_at.desc())
            .limit(50)
        )
        tasks = result.scalars().all()
        return [self._task_to_dict(t) for t in tasks]

    def _task_to_dict(self, task: ModelingTask) -> Dict[str, Any]:
        """将 ModelingTask ORM 对象转为字典"""
        return {
            "task_id": task.task_id,
            "project_id": task.project_id,
            "status": task.status,
            "progress": task.progress,
            "current_step": task.current_step,
            "quality_score": task.quality_score,
            "quality_level": task.quality_level,
            "passed_principles": task.passed_principles or [],
            "failed_principles": task.failed_principles or [],
            "iterations": task.iterations,
            "error_message": task.error_message,
            "created_at": task.created_at.isoformat() if task.created_at else None,
            "started_at": task.started_at.isoformat() if task.started_at else None,
            "completed_at": task.completed_at.isoformat() if task.completed_at else None,
            "ontology_id": task.ontology_id,
        }

    async def get_modeling_task_status(self, task_id: str, db: AsyncSession) -> Optional[Dict[str, Any]]:
        """获取建模任务状态"""
        result = await db.execute(
            select(ModelingTask).where(ModelingTask.task_id == task_id)
        )
        task = result.scalar_one_or_none()
        if not task:
            return None

        # 僵尸任务检测：pending 超过 2 分钟或 running 超过 30 分钟且无后台 Task
        if task.status in ('pending', 'running') and task.task_id not in self._background_tasks:
            from datetime import timedelta
            now = datetime.now()
            stale = False
            if task.status == 'pending' and task.created_at and (now - task.created_at) > timedelta(minutes=2):
                stale = True
            elif task.status == 'running' and task.started_at and (now - task.started_at) > timedelta(minutes=30):
                stale = True
            if stale:
                task.status = 'failed'
                task.error_message = '任务执行异常中断（后台进程丢失）'
                task.completed_at = now
                await db.commit()
                await db.refresh(task)

        return {
            "task_id": task.task_id,
            "status": task.status,
            "progress": task.progress or 0,
            "current_step": task.current_step,
            "result": {"ontology_id": task.ontology_id} if task.ontology_id else None,
            "error": task.error_message,
            "quality_score": task.quality_score,
            "quality_level": task.quality_level,
            "passed_principles": task.passed_principles or [],
            "failed_principles": task.failed_principles or [],
            "iterations": task.iterations or 0,
            "checker_results": task.checker_results or [],
            "passed_checks": task.passed_principles or [],
            "failed_checks": task.failed_principles or [],
            "quality_reasoning": task.quality_score,
            "_ai_strengths": [],
            "_ai_weaknesses": [],
            "_ai_suggestions": [],
            "_degraded": False,
            "created_at": task.created_at.isoformat() if task.created_at else None,
            "started_at": task.started_at.isoformat() if task.started_at else None,
            "completed_at": task.completed_at.isoformat() if task.completed_at else None,
            "project_id": task.project_id,
            "ontology_id": task.ontology_id,
        }

    async def assess_quality(self, schemas: List[TableSchema]) -> Dict[str, Any]:
        """评估数据质量"""
        checklist = []
        issues = []
        score = 100

        for schema in schemas:
            if not schema.table_comment:
                checklist.append({
                    "table": schema.table_name,
                    "check": "表注释",
                    "passed": False,
                    "message": "表缺少注释"
                })
                issues.append({"type": "missing_comment", "table": schema.table_name})
                score -= 5

            columns = schema.columns or []
            for col in columns:
                if not col.get("comment"):
                    checklist.append({
                        "table": schema.table_name,
                        "check": "字段注释",
                        "passed": False,
                        "message": f"字段 {col.get('name')} 缺少注释"
                    })
                    issues.append({
                        "type": "missing_column_comment",
                        "table": schema.table_name,
                        "column": col.get("name")
                    })
                    score -= 2

        return {
            "score": max(0, score),
            "checklist": checklist,
            "issues": issues
        }

    def create_modeling_task(self, project_id: int, datasource_ids: List[int]) -> str:
        """Create a modeling task and return task ID (legacy sync method)"""
        import uuid
        task_id = f"ont_task_{uuid.uuid4().hex[:12]}"
        return task_id

    async def cancel_modeling_task(self, task_id: str) -> bool:
        """Cancel a modeling task"""
        # 取消正在执行的 asyncio Task
        bg_task = self._background_tasks.pop(task_id, None)
        if bg_task and not bg_task.done():
            bg_task.cancel()
            logger.info(f"Cancelled async task for modeling: {task_id}")
        
        from app.database import AsyncSessionLocal
        async with AsyncSessionLocal() as db:
            task = await self._get_task_by_task_id(db, task_id)
            if not task:
                return False
            if task.status in ["completed", "failed", "cancelled"]:
                return False
            task.status = "cancelled"
            task.completed_at = datetime.now()
            await db.commit()
            logger.info(f"Cancelled modeling task: {task_id}")
            return True

    async def delete_modeling_task(self, task_id: str) -> bool:
        """Delete a modeling task (only cancelled/failed/completed)"""
        # 先取消可能还在运行的后台任务
        bg_task = self._background_tasks.pop(task_id, None)
        if bg_task and not bg_task.done():
            bg_task.cancel()
            logger.info(f"Cancelled async task for deleted modeling: {task_id}")
        
        from app.database import AsyncSessionLocal
        async with AsyncSessionLocal() as db:
            task = await self._get_task_by_task_id(db, task_id)
            if not task:
                return False
            if task.status in ["pending", "running"]:
                # 也允许删除 pending/running，但先标记为 cancelled 再删
                task.status = "cancelled"
                task.completed_at = datetime.now()
                await db.commit()
            await db.delete(task)
            await db.commit()
            logger.info(f"Deleted modeling task: {task_id}")
            return True

    async def collect_modeling_context(
        self,
        db: AsyncSession,
        project_id: int,
        datasource_ids: List[int]
    ) -> Dict[str, Any]:
        """收集本体建模所需的完整上下文

        包括：
        1. 数据源Schema（表结构、字段、外键）
        2. 知识提取结果（实体、关系、术语、规则）
        3. ArtifactBundle（逻辑表、语义分析）
        4. ConfirmedLogicalTable（已确认的逻辑表）
        """
        logger.info(f"Collecting modeling context for project {project_id}, datasources: {datasource_ids}")

        document_context = await self._collect_document_sources(db, project_id, datasource_ids)

        # 1. 收集数据源Schema
        schemas_context = await self._collect_datasource_schemas(db, project_id, datasource_ids)

        # 2. 收集知识提取结果
        knowledge_context = await self._collect_knowledge_context(db, project_id, datasource_ids)

        # 3. 收集ArtifactBundle
        artifact_context = await self._collect_artifact_bundles(db, project_id, datasource_ids)

        # 4. 收集ConfirmedLogicalTable
        logical_tables_context = await self._collect_confirmed_logical_tables(db, project_id, datasource_ids)

        context = {
            "schemas": schemas_context,
            "knowledge": knowledge_context,
            "artifacts": artifact_context,
            "logical_tables": logical_tables_context,
            "document_evidence": document_context,
            "metadata": {
                "project_id": project_id,
                "datasource_ids": datasource_ids,
                "collected_at": datetime.now().isoformat()
            }
        }

        logger.info(f"Context collected: {schemas_context['total_tables']} tables, "
                   f"{len(knowledge_context['entities'])} entities, "
                   f"{len(artifact_context['bundles'])} bundles")

        return context

    async def _collect_document_sources(
        self,
        db: AsyncSession,
        project_id: int,
        datasource_ids: List[int],
    ) -> Dict[str, Any]:
        """收集文档型建模源依据；文档源不需要结构化 connector。"""
        documents: List[Dict[str, Any]] = []
        if not datasource_ids:
            return {"documents": documents, "total_documents": 0, "total_chunks": 0}

        result = await db.execute(
            select(DataSource).where(
                DataSource.project_id == project_id,
                DataSource.id.in_(datasource_ids),
            )
        )
        datasources = result.scalars().all()
        for datasource in datasources:
            if not _is_document_source(datasource):
                continue
            source_result = await db.execute(
                select(KnowledgeSource)
                .where(
                    KnowledgeSource.project_id == project_id,
                    KnowledgeSource.datasource_id == datasource.id,
                    KnowledgeSource.source_kind == "document_source",
                )
                .order_by(KnowledgeSource.created_at.desc(), KnowledgeSource.id.desc())
            )
            knowledge_source = source_result.scalars().first()
            from services.document_source_evidence import build_document_evidence_from_datasource_with_chunks

            evidence = await build_document_evidence_from_datasource_with_chunks(
                db,
                datasource,
                project_id=project_id,
                content=getattr(knowledge_source, "content", None),
            )
            evidence["knowledge_items"] = await _collect_document_knowledge_items(
                db,
                project_id=project_id,
                datasource_id=int(datasource.id),
            )
            documents.append(evidence)

        return {
            "documents": documents,
            "total_documents": len(documents),
            "total_chunks": sum(int(item.get("chunk_count") or 0) for item in documents),
            "source_type": "document_source" if documents else None,
        }

    async def _collect_datasource_schemas(
        self,
        db: AsyncSession,
        project_id: int,
        datasource_ids: List[int]
    ) -> Dict[str, Any]:
        """收集数据源Schema上下文"""
        all_schemas = []

        for ds_id in datasource_ids:
            # 1. 从数据库获取已镜像的Schema
            result = await db.execute(
                select(TableSchema)
                .join(DataSource)
                .where(
                    DataSource.id == ds_id,
                    DataSource.project_id == project_id
                )
            )
            tables = result.scalars().all()

            # 2. 如果没有镜像，实时拉取
            if not tables:
                datasource_result = await db.execute(
                    select(DataSource).where(
                        DataSource.id == ds_id,
                        DataSource.project_id == project_id
                    )
                )
                datasource = datasource_result.scalar_one_or_none()

                if datasource:
                    if _is_document_source(datasource):
                        logger.info(
                            "Datasource %s is document_source; skip structured connector schema fetch",
                            ds_id,
                        )
                        continue
                    try:
                        from services.connector_manager import connector_manager
                        connector = connector_manager.get_connector(
                            datasource.type,
                            datasource.config
                        )
                        await connector.connect()
                        tables = await connector.fetch_schemas()
                        await connector.close()
                    except Exception as e:
                        logger.warning(f"Failed to fetch schema from datasource {ds_id}: {e}")
                        continue

            # 3. 转换为标准格式
            for table in tables:
                columns = table.columns if hasattr(table, 'columns') else []
                if isinstance(columns, str):
                    import json
                    try:
                        columns = json.loads(columns)
                    except:
                        columns = []

                schema_dict = {
                    "datasource_id": ds_id,
                    "table_name": table.table_name if hasattr(table, 'table_name') else str(table),
                    "comment": getattr(table, 'comment', '') or getattr(table, 'table_comment', ''),
                    "columns": [
                        {
                            "name": col.get("name") if isinstance(col, dict) else getattr(col, "name", ""),
                            "type": col.get("type") if isinstance(col, dict) else getattr(col, "type", ""),
                            "nullable": col.get("nullable", True) if isinstance(col, dict) else getattr(col, "nullable", True),
                            "primary_key": col.get("primary_key", False) if isinstance(col, dict) else getattr(col, "primary_key", False),
                            "comment": col.get("comment", "") if isinstance(col, dict) else getattr(col, "comment", "")
                        }
                        for col in columns
                    ],
                    "foreign_keys": getattr(table, 'foreign_keys', []) or []
                }
                all_schemas.append(schema_dict)

        return {
            "tables": all_schemas,
            "total_tables": len(all_schemas),
            "total_columns": sum(len(t["columns"]) for t in all_schemas)
        }

    async def _collect_knowledge_context(
        self,
        db: AsyncSession,
        project_id: int,
        datasource_ids: List[int]
    ) -> Dict[str, Any]:
        """收集知识提取上下文（默认排除「来源已删」的素材）。

        2026-10-09 用户口径：数据源删除后知识**保留**，但建模证据默认不引用，
        否则「重新上传/重新识别后重新建模」会把上个来源的结论当成本次证据。
        排除范围由 `services.knowledge_source_lifecycle` 的「来源已删」标记决定。
        """
        from services.knowledge_source_lifecycle import (
            exclude_removed_origin,
            removed_extraction_job_ids,
        )

        removed_job_ids = await removed_extraction_job_ids(db, project_id=int(project_id))

        # 1. 获取实体（KnowledgeObject）
        entities_result = await db.execute(
            select(KnowledgeObject)
            .where(
                KnowledgeObject.project_id == project_id,
                exclude_removed_origin(
                    KnowledgeObject.created_from_job_id, removed_job_ids
                ),
            )
        )
        entities = entities_result.scalars().all()

        # 2. 获取关系（KnowledgeRelation）
        relations_result = await db.execute(
            select(KnowledgeRelation)
            .where(
                KnowledgeRelation.project_id == project_id,
                exclude_removed_origin(
                    KnowledgeRelation.created_from_job_id, removed_job_ids
                ),
            )
        )
        relations = relations_result.scalars().all()

        # 3. 获取术语（KnowledgeTerm）
        terms_result = await db.execute(
            select(KnowledgeTerm)
            .where(
                KnowledgeTerm.project_id == project_id,
                exclude_removed_origin(
                    KnowledgeTerm.created_from_job_id, removed_job_ids
                ),
            )
        )
        terms = terms_result.scalars().all()

        # 4. 获取规则（KnowledgeRule）
        rules_result = await db.execute(
            select(KnowledgeRule)
            .where(
                KnowledgeRule.project_id == project_id,
                exclude_removed_origin(
                    KnowledgeRule.created_from_job_id, removed_job_ids
                ),
            )
        )
        rules = rules_result.scalars().all()

        return {
            "entities": [
                {
                    "name": e.canonical_name,
                    "display_name": e.display_name,
                    "type": e.object_type,
                    "description": e.definition,
                    "domain": e.domain,
                    "confidence": e.confidence
                }
                for e in entities
            ],
            "relations": [
                {
                    "from_entity": r.from_object_name if hasattr(r, 'from_object_name') else None,
                    "to_entity": r.to_object_name if hasattr(r, 'to_object_name') else None,
                    "relation_type": r.relation_type if hasattr(r, 'relation_type') else None,
                    "description": r.description if hasattr(r, 'description') else None
                }
                for r in relations
            ],
            "terms": [
                {
                    "term": t.term if hasattr(t, 'term') else t.canonical_name if hasattr(t, 'canonical_name') else None,
                    "definition": t.definition if hasattr(t, 'definition') else None,
                    "category": t.category if hasattr(t, 'category') else None
                }
                for t in terms
            ],
            "rules": [
                {
                    "rule_name": r.name if hasattr(r, 'name') else None,
                    "rule_type": r.rule_type if hasattr(r, 'rule_type') else None,
                    "rule_content": r.content if hasattr(r, 'content') else None
                }
                for r in rules
            ]
        }

    async def _collect_artifact_bundles(
        self,
        db: AsyncSession,
        project_id: int,
        datasource_ids: List[int]
    ) -> Dict[str, Any]:
        """收集ArtifactBundle上下文"""

        bundles_result = await db.execute(
            select(ArtifactBundle)
            .where(
                ArtifactBundle.project_id == project_id,
                ArtifactBundle.data_source_id.in_(datasource_ids),
                ArtifactBundle.status == "confirmed"
            )
        )
        bundles = bundles_result.scalars().all()

        return {
            "bundles": [
                {
                    "datasource_id": b.data_source_id,
                    "summary": b.summary or {},
                    "status": b.status
                }
                for b in bundles
            ]
        }

    async def _collect_confirmed_logical_tables(
        self,
        db: AsyncSession,
        project_id: int,
        datasource_ids: List[int]
    ) -> Dict[str, Any]:
        """收集已确认的逻辑表"""

        tables_result = await db.execute(
            select(ConfirmedLogicalTable)
            .where(
                ConfirmedLogicalTable.project_id == project_id,
                ConfirmedLogicalTable.data_source_id.in_(datasource_ids)
            )
        )
        tables = tables_result.scalars().all()

        return {
            "tables": [
                {
                    "table_name": t.name,
                    "display_name": t.display_name,
                    "datasource_id": t.data_source_id,
                    "columns": t.columns or [],
                    "primary_key_fields": t.primary_key_fields or []
                }
                for t in tables
            ]
        }


# Global instance
ontology_service = OntologyService()

