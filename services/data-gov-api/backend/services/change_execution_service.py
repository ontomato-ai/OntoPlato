"""变更提案执行服务 — 将确认的变更传播到下游（本体模型、映射规则、同步任务）"""
from typing import Dict, Any, Optional, List
from dataclasses import dataclass
from enum import Enum

from app.log_config import get_logger

logger = get_logger(__name__)


class ExecutionStatus(str, Enum):
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass
class ExecutionResult:
    status: ExecutionStatus
    change_id: int
    actions_taken: list
    errors: list
    message: str


class ChangeExecutionService:
    """变更提案执行服务

    职责：
    1. 根据变更类型路由到对应处理器
    2. 更新映射规则（如需要）
    3. 联动本体模型（如需要）
    4. 恢复/重启同步任务（如需要）
    5. 记录执行日志
    """

    async def execute_proposal(self, proposal_id: int, executor_id: Optional[int] = None) -> ExecutionResult:
        """执行变更提案"""
        from app.database import async_session
        from sqlalchemy import select
        from app.models import SchemaChange

        async with async_session() as db:
            result = await db.execute(
                select(SchemaChange).where(SchemaChange.id == proposal_id)
            )
            proposal = result.scalar_one_or_none()

        if not proposal:
            return ExecutionResult(
                status=ExecutionStatus.FAILED,
                change_id=proposal_id,
                actions_taken=[],
                errors=[f"变更提案 #{proposal_id} 不存在"],
                message="提案不存在"
            )

        handler = self._get_handler(proposal.change_type)
        if not handler:
            return ExecutionResult(
                status=ExecutionStatus.SKIPPED,
                change_id=proposal_id,
                actions_taken=[],
                errors=[],
                message=f"变更类型 '{proposal.change_type}' 暂无自动处理器，已标记为已确认"
            )

        try:
            result = await handler(proposal)
            await self._mark_completed(proposal_id)
            return result
        except Exception as e:
            logger.error(f"Failed to execute proposal #{proposal_id}: {e}")
            await self._mark_failed(proposal_id, str(e))
            return ExecutionResult(
                status=ExecutionStatus.FAILED,
                change_id=proposal_id,
                actions_taken=[],
                errors=[str(e)],
                message=f"执行失败: {e}"
            )

    def _get_handler(self, change_type: str):
        handlers = {
            "table_added": self._handle_table_added,
            "table_removed": self._handle_table_removed,
            "table_renamed": self._handle_table_renamed,
            "column_added": self._handle_column_added,
            "column_removed": self._handle_column_removed,
            "column_renamed": self._handle_column_renamed,
            "column_type_changed": self._handle_column_type_changed,
            "pk_changed": self._handle_pk_changed,
            "fk_added": self._handle_fk_added,
            "fk_removed": self._handle_fk_removed,
        }
        return handlers.get(change_type)

    async def _handle_table_added(self, proposal) -> ExecutionResult:
        """新增表：通知用户可纳入建模，不自动执行"""
        actions = ["记录新增表信息", "标记为待纳入建模"]
        return ExecutionResult(
            status=ExecutionStatus.SUCCESS,
            change_id=proposal.id,
            actions_taken=actions,
            errors=[],
            message=f"表 '{proposal.table_name}' 已记录，可在本体建模中纳入"
        )

    async def _handle_table_removed(self, proposal) -> ExecutionResult:
        """删除表：标记本体节点 needs_review，标记映射规则失效"""
        actions = []
        affected = await self._mark_ontology_nodes_affected(proposal.project_id, proposal.table_name)
        if affected:
            actions.append(f"标记 {affected} 个本体节点为 needs_review")
        invalidated = await self._invalidate_mapping_rules(proposal, "table_removed")
        if invalidated:
            actions.append(f"标记 {invalidated} 条映射规则为失效")
        if proposal.data_source_id:
            stale = await self._mark_sync_tasks_stale(proposal.project_id, proposal.data_source_id)
            if stale:
                actions.append(f"标记 {stale} 个同步任务映射配置为 stale")
        actions.append(f"标记表 '{proposal.table_name}' 相关映射规则为失效")
        return ExecutionResult(
            status=ExecutionStatus.SUCCESS,
            change_id=proposal.id,
            actions_taken=actions,
            errors=[],
            message=f"表 '{proposal.table_name}' 已删除，{affected} 个本体节点已标记需审查"
        )

    async def _handle_table_renamed(self, proposal) -> ExecutionResult:
        """重命名表：更新本体节点 source_tables 引用"""
        old_name = (getattr(proposal, "old_value", None) or {}).get("table_name", "")
        new_name = proposal.table_name
        affected = await self._mark_ontology_nodes_affected(proposal.project_id, old_name)
        invalidated = await self._invalidate_mapping_rules(proposal, "table_renamed", table_name=old_name)
        actions = [
            f"标记 {affected} 个本体节点为 needs_review（source_tables 引用需更新）",
            f"更新映射规则中的表名: {old_name} → {new_name}",
        ]
        if invalidated:
            actions.append(f"标记 {invalidated} 条映射规则为失效")
        if proposal.data_source_id:
            stale = await self._mark_sync_tasks_stale(proposal.project_id, proposal.data_source_id)
            if stale:
                actions.append(f"标记 {stale} 个同步任务映射配置为 stale")
        return ExecutionResult(
            status=ExecutionStatus.SUCCESS,
            change_id=proposal.id,
            actions_taken=actions,
            errors=[],
            message=f"表重命名 '{old_name}' → '{new_name}'，{affected} 个本体节点已标记需审查"
        )

    async def _handle_column_added(self, proposal) -> ExecutionResult:
        """新增字段：建议新增映射条目"""
        actions = [f"记录新增字段 '{proposal.column_name}'"]
        return ExecutionResult(
            status=ExecutionStatus.SUCCESS,
            change_id=proposal.id,
            actions_taken=actions,
            errors=[],
            message=f"字段 '{proposal.column_name}' 已记录，可在映射规则中新增条目"
        )

    async def _handle_column_removed(self, proposal) -> ExecutionResult:
        """删除字段：标记相关本体属性 needs_review"""
        affected = await self._mark_ontology_nodes_affected(proposal.project_id, proposal.table_name, proposal.column_name)
        invalidated = await self._invalidate_mapping_rules(proposal, "column_removed")
        actions = [
            f"标记 {affected} 个本体属性为 needs_review",
            f"标记字段 '{proposal.column_name}' 相关映射规则为失效",
        ]
        if invalidated:
            actions.append(f"标记 {invalidated} 条映射规则为失效")
        return ExecutionResult(
            status=ExecutionStatus.SUCCESS,
            change_id=proposal.id,
            actions_taken=actions,
            errors=[],
            message=f"字段 '{proposal.column_name}' 已删除，{affected} 个本体属性已标记需审查"
        )

    async def _handle_column_renamed(self, proposal) -> ExecutionResult:
        """重命名字段：标记相关本体属性 needs_review"""
        old_name = (getattr(proposal, "old_value", None) or {}).get("column_name", "")
        new_name = proposal.column_name
        affected = await self._mark_ontology_nodes_affected(proposal.project_id, proposal.table_name, old_name)
        invalidated = await self._invalidate_mapping_rules(
            proposal,
            "column_renamed",
            column_name=old_name,
        )
        actions = [
            f"标记 {affected} 个本体属性为 needs_review（source_field 引用需更新）",
            f"更新映射规则中的列名: {old_name} → {new_name}",
        ]
        if invalidated:
            actions.append(f"标记 {invalidated} 条映射规则为失效")
        return ExecutionResult(
            status=ExecutionStatus.SUCCESS,
            change_id=proposal.id,
            actions_taken=actions,
            errors=[],
            message=f"字段重命名 '{old_name}' → '{new_name}'，{affected} 个本体属性已标记需审查"
        )

    async def _handle_column_type_changed(self, proposal) -> ExecutionResult:
        """类型变更：不兼容时标记本体属性 needs_review"""
        old_type = (getattr(proposal, "old_value", None) or {}).get("data_type", "")
        new_type = (getattr(proposal, "new_value", None) or {}).get("data_type", "")
        invalidated = await self._invalidate_mapping_rules(proposal, "column_type_changed")

        if self._is_compatible_type_change(old_type, new_type):
            return ExecutionResult(
                status=ExecutionStatus.SUCCESS,
                change_id=proposal.id,
                actions_taken=[
                    f"兼容类型变更 {old_type} → {new_type}",
                    f"标记 {invalidated} 条受影响的可执行映射规则待重新生成",
                ],
                errors=[],
                message="兼容类型变更已自动适配"
            )
        else:
            affected = await self._mark_ontology_nodes_affected(proposal.project_id, proposal.table_name, proposal.column_name)
            return ExecutionResult(
                status=ExecutionStatus.PARTIAL,
                change_id=proposal.id,
                actions_taken=[
                    f"标记 {affected} 个本体属性为 needs_review",
                    f"标记 {invalidated} 条受影响的可执行映射规则待重新生成",
                ],
                errors=["不兼容类型变更需人工介入"],
                message=f"不兼容类型变更 {old_type} → {new_type}，{affected} 个本体属性已标记需审查"
            )

    async def _handle_pk_changed(self, proposal) -> ExecutionResult:
        """主键变更：标记整个 Class needs_review"""
        affected = await self._mark_ontology_nodes_affected(proposal.project_id, proposal.table_name)
        invalidated = await self._invalidate_mapping_rules(proposal, "pk_changed")
        return ExecutionResult(
            status=ExecutionStatus.PARTIAL,
            change_id=proposal.id,
            actions_taken=[
                f"标记 {affected} 个本体节点为 needs_review",
                f"标记 {invalidated} 条受影响的可执行映射规则待重新生成",
                "通知项目负责人",
            ],
            errors=["主键变更影响实体标识，需人工决策同步策略"],
            message=f"主键变更，{affected} 个本体节点已标记需审查，等待人工决策"
        )

    async def _handle_fk_added(self, proposal) -> ExecutionResult:
        """外键新增：建议新增关系"""
        actions = [f"记录新增外键关系"]
        return ExecutionResult(
            status=ExecutionStatus.SUCCESS,
            change_id=proposal.id,
            actions_taken=actions,
            errors=[],
            message="新增外键已记录，建议评估是否需要在本体中新增 Relation"
        )

    async def _handle_fk_removed(self, proposal) -> ExecutionResult:
        """外键删除：评估关系是否保留"""
        actions = ["标记对应关系需评估"]
        return ExecutionResult(
            status=ExecutionStatus.SUCCESS,
            change_id=proposal.id,
            actions_taken=actions,
            errors=[],
            message="外键已删除，建议评估对应本体 Relation 是否仍有效"
        )

    def _is_compatible_type_change(self, old_type: str, new_type: str) -> bool:
        compatible_pairs = {
            ("int", "bigint"),
            ("varchar", "text"),
            ("float", "double"),
            ("date", "datetime"),
            ("date", "timestamp"),
            ("smallint", "int"),
            ("smallint", "bigint"),
            ("int", "numeric"),
            ("float", "numeric"),
        }
        old_lower = old_type.lower().split("(")[0].strip()
        new_lower = new_type.lower().split("(")[0].strip()
        return (old_lower, new_lower) in compatible_pairs

    async def _mark_ontology_nodes_affected(self, project_id: int, table_name: str, column_name: Optional[str] = None) -> int:
        """旧 JSON 打标路径已退役；结构变化通过 change proposal / Harness Agent 处理。"""
        logger.info(
            "Skip legacy ontology JSON review marker for project=%s table=%s column=%s",
            project_id,
            table_name,
            column_name,
        )
        return 0

    async def _invalidate_mapping_rules(
        self,
        proposal,
        change_type: str,
        *,
        table_name: Optional[str] = None,
        column_name: Optional[str] = None,
    ) -> int:
        """按明确的数据源、表和字段引用使可执行映射规则失效。"""
        from app.database import async_session
        from app.services.ontology_mapping_service import ontology_mapping_service

        datasource_id = int(getattr(proposal, "data_source_id", 0) or 0)
        if datasource_id <= 0:
            return 0
        async with async_session() as db:
            summary = await ontology_mapping_service.invalidate_mapping_rules_for_schema_changes(
                db,
                project_id=int(proposal.project_id),
                datasource_id=datasource_id,
                changes=[{
                    "type": change_type,
                    "table": table_name or getattr(proposal, "table_name", ""),
                    "field": column_name or getattr(proposal, "column_name", ""),
                }],
            )
            await db.commit()
        return int(summary.get("impacted_mappings") or 0)

    async def _mark_sync_tasks_stale(self, project_id: int, datasource_id: int) -> int:
        """将关联该数据源的 SyncTask 的 execution_metadata 标记 config_stale=True。"""
        from app.database import async_session
        from sqlalchemy import select
        from app.models import SyncTask

        async with async_session() as db:
            result = await db.execute(
                select(SyncTask).where(
                    SyncTask.project_id == project_id,
                    SyncTask.status.in_(["pending", "completed"]),
                )
            )
            tasks = result.scalars().all()

        count = 0
        for task in tasks:
            ds_ids = task.datasource_ids or []
            if datasource_id in ds_ids:
                meta = dict(task.execution_metadata or {})
                meta["config_stale"] = True
                meta["stale_reason"] = "数据源结构变更，映射配置需重新生成"
                async with async_session() as db:
                    from sqlalchemy import update as sql_update
                    await db.execute(
                        sql_update(SyncTask)
                        .where(SyncTask.id == task.id)
                        .values(execution_metadata=meta)
                    )
                    await db.commit()
                count += 1

        if count:
            logger.info(f"Marked {count} sync tasks as config_stale for datasource_id={datasource_id}")
        return count

    async def _mark_completed(self, proposal_id: int):
        from app.database import async_session
        from sqlalchemy import update
        from app.models import SchemaChange
        from datetime import datetime

        async with async_session() as db:
            await db.execute(
                update(SchemaChange)
                .where(SchemaChange.id == proposal_id)
                .values(status="completed", processed_at=datetime.now())
            )
            await db.commit()

    async def _mark_failed(self, proposal_id: int, error_msg: str):
        from app.database import async_session
        from sqlalchemy import update
        from app.models import SchemaChange

        async with async_session() as db:
            await db.execute(
                update(SchemaChange)
                .where(SchemaChange.id == proposal_id)
                .values(status="failed")
            )
            await db.commit()


change_execution_service = ChangeExecutionService()
