"""交互类工具适配器 - 用于 Agent 与用户的多轮交互。

这些工具让 Agent 能够：
1. 主动向用户追问缺失的参数
2. 解析用户的模糊输入并匹配到具体实体
3. 请求用户确认高风险操作
"""

from typing import Any, Dict, List, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from langgraph.errors import GraphBubbleUp
from langgraph.types import interrupt

from app.log_config import get_logger
from services.ontology_repository import OntologyRepository
from services.tools.tool_result import ToolResult
from services.ai_runtime.user_input_contract import (
    AskContractError,
    answer_to_message,
    answer_to_user_input,
    build_user_input_request,
    normalize_ask_answer,
    normalize_ask_questions,
    redact_ask_answer,
)

logger = get_logger(__name__)


async def adapter_ask_user(
    *,
    db: AsyncSession,
    conversation: Any,
    project_id: Optional[int],
    question: str = "",
    param_name: str = "user_input",
    param_type: str = "text",
    options: Optional[List[Dict[str, Any]]] = None,
    context: Optional[str] = None,
    questions: Optional[List[Dict[str, Any]]] = None,
    ask_request_id: Optional[str] = None,
    blocking: bool = True,
    **kwargs,
) -> ToolResult:
    """向用户追问缺失的参数。

    Agent 在检测到执行任务所需的参数缺失时，调用此工具暂停执行并向用户提问。
    用户回复后，LangGraph 会自动恢复执行，Agent 可以继续处理。

    Args:
        question: 要问用户的问题（自然语言）
        param_name: 参数名称（如 "datasource_id", "table_names"）
        param_type: 参数类型（"single_choice" / "multiple_choice" / "text" / "number"）
        options: 可选项列表（用于 choice 类型），每项包含 {value, label, description}
        context: 额外的上下文信息，帮助用户理解为什么需要这个参数

    Returns:
        ToolResult，包含用户的回复（通过 interrupt 机制获取）

    示例:
        # Agent 检测到缺少数据源选择
        result = await adapter_ask_user(
            question="请选择要用于本体建模的数据源",
            param_name="datasource_ids",
            param_type="multiple_choice",
            options=[
                {"value": "1", "label": "客户数据库", "description": "包含 5 张表"},
                {"value": "2", "label": "订单数据库", "description": "包含 8 张表"},
            ],
            context="本体建模需要至少一个数据源作为输入"
        )
        # 用户回复后，result.payload["user_input"] 包含用户选择的值
    """
    try:
        normalized_questions = normalize_ask_questions(
            questions=questions,
            question=question,
            param_name=param_name,
            param_type=param_type,
            options=options,
            context=context or "",
        )
        user_input_request = build_user_input_request(
            questions=normalized_questions,
            ask_request_id=ask_request_id,
            blocking=blocking,
        )
    except AskContractError as exc:
        return ToolResult(
            success=False,
            error=str(exc),
            payload={"param_name": param_name},
        )

    logger.info(
        f"[ask_user] Agent requesting user input for param '{param_name}' (type: {param_type})"
    )

    # 使用 LangGraph 的 interrupt() 机制暂停执行
    # 这会触发 SSE 事件 "user_input_required"，前端显示 UI
    # 用户回复后，通过 Command(resume={"user_input": ...}) 恢复执行
    try:
        # interrupt() 返回用户通过 resume 传入的值
        user_response = interrupt(user_input_request)

        answer = normalize_ask_answer(user_response, normalized_questions)
        legacy_user_input = (
            answer_to_user_input(answer)
            if isinstance(user_response, dict) and isinstance(user_response.get("answers"), list)
            else user_response
        )
        redacted_answer = redact_ask_answer(answer, normalized_questions)
        redacted_user_input = answer_to_user_input(redacted_answer)

        logger.info(
            "[ask_user] Received response for param '%s' (structured=%s)",
            param_name,
            isinstance(user_response, dict) and isinstance(user_response.get("answers"), list),
        )

        return ToolResult(
            success=True,
            payload={
                "ask_request_id": user_input_request["ask_request_id"],
                "questions": normalized_questions,
                "answer": answer,
                "answers": answer["answers"],
                "param_name": param_name or normalized_questions[0]["id"],
                "param_type": param_type or normalized_questions[0]["input_kind"],
                "user_input": legacy_user_input,
                "question": question or normalized_questions[0]["question"],
            },
            summary=(
                f"用户已回复参数 '{param_name}'"
                if len(normalized_questions) == 1 and param_name
                else "用户已完成 Harness 问题回答"
            ),
            display={
                "type": "user_input_received",
                "param_name": param_name,
                "ask_request_id": user_input_request["ask_request_id"],
                "value": redacted_user_input,
                "answer": redacted_answer,
            },
        )

    except GraphBubbleUp:
        raise
    except Exception as e:
        logger.error(f"[ask_user] Failed to get user input for param '{param_name}': {e}", exc_info=True)
        return ToolResult(
            success=False,
            error=f"获取用户输入失败: {str(e)}",
            payload={"param_name": param_name},
        )


async def adapter_resolve_fuzzy_param(
    *,
    db: AsyncSession,
    conversation: Any,
    project_id: Optional[int],
    param_name: str,
    user_input: str,
    entity_type: str,
    search_scope: Optional[str] = None,
    **kwargs,
) -> ToolResult:
    """解析用户的模糊输入，匹配到具体的实体。

    当用户提供的参数值是模糊的自然语言（如"客户相关的表"），Agent 调用此工具
    将其解析为具体的实体 ID 或名称。

    Args:
        param_name: 参数名称（如 "datasource_ids", "table_names"）
        user_input: 用户的模糊输入（自然语言）
        entity_type: 要匹配的实体类型（"datasource" / "table" / "class" / "domain"）
        search_scope: 搜索范围限制（如 "datasource_id=123" 表示只在该数据源内搜索表）

    Returns:
        ToolResult，包含匹配到的实体列表

    示例:
        # 用户说"客户相关的表"
        result = await adapter_resolve_fuzzy_param(
            param_name="table_names",
            user_input="客户相关的表",
            entity_type="table",
            search_scope="datasource_id=123"
        )
        # result.payload["matches"] = [
        #     {"id": "customer", "name": "customer", "score": 0.95},
        #     {"id": "customer_order", "name": "customer_order", "score": 0.82},
        # ]
    """
    from sqlalchemy import select, or_
    from app.models.data_access import DataSource, SourceTable

    logger.info(
        f"[resolve_fuzzy_param] Resolving fuzzy input for param '{param_name}': "
        f"'{user_input}' (entity_type: {entity_type})"
    )

    try:
        matches = []

        if entity_type == "datasource":
            # 搜索数据源
            stmt = select(DataSource).where(DataSource.project_id == project_id)
            if user_input:
                # 模糊匹配名称或描述
                search_pattern = f"%{user_input}%"
                stmt = stmt.where(
                    or_(
                        DataSource.datasource_name.ilike(search_pattern),
                        DataSource.description.ilike(search_pattern),
                    )
                )

            result = await db.execute(stmt)
            datasources = result.scalars().all()

            for ds in datasources:
                matches.append({
                    "id": str(ds.id),
                    "name": ds.datasource_name,
                    "type": ds.datasource_type,
                    "description": ds.description or "",
                    "score": 1.0 if user_input.lower() in ds.datasource_name.lower() else 0.7,
                })

        elif entity_type == "table":
            # 搜索表
            stmt = select(SourceTable)

            # 解析 search_scope
            if search_scope and "datasource_id=" in search_scope:
                datasource_id = int(search_scope.split("=")[1])
                stmt = stmt.where(SourceTable.datasource_id == datasource_id)
            elif project_id:
                # 通过 datasource 关联到 project
                stmt = stmt.join(DataSource).where(DataSource.project_id == project_id)

            if user_input:
                search_pattern = f"%{user_input}%"
                stmt = stmt.where(
                    or_(
                        SourceTable.table_name.ilike(search_pattern),
                        SourceTable.table_comment.ilike(search_pattern),
                    )
                )

            result = await db.execute(stmt)
            tables = result.scalars().all()

            for table in tables:
                matches.append({
                    "id": table.table_name,
                    "name": table.table_name,
                    "comment": table.table_comment or "",
                    "datasource_id": str(table.datasource_id),
                    "score": 1.0 if user_input.lower() in table.table_name.lower() else 0.7,
                })

        elif entity_type == "class":
            # 搜索本体类
            if not project_id:
                return ToolResult(
                    success=False,
                    error="搜索本体类需要指定 project_id",
                )

            result = await OntologyRepository(db).search_entities(
                project_id=int(project_id),
                q=user_input,
                limit=20,
            )
            for entity in result.get("items") or []:
                class_name = entity.get("name_en") or entity.get("entity_key") or ""
                display_name = entity.get("name_zh") or class_name
                matches.append({
                    "id": class_name,
                    "name": class_name,
                    "display_name": display_name,
                    "score": 1.0 if user_input.lower() in str(class_name).lower() else 0.8,
                })

        # 按匹配分数排序
        matches.sort(key=lambda x: x["score"], reverse=True)

        logger.info(
            f"[resolve_fuzzy_param] Found {len(matches)} matches for '{user_input}'"
        )

        return ToolResult(
            success=True,
            payload={
                "param_name": param_name,
                "user_input": user_input,
                "entity_type": entity_type,
                "matches": matches,
                "match_count": len(matches),
            },
            summary=f"找到 {len(matches)} 个匹配的{entity_type}",
            display={
                "type": "fuzzy_match_result",
                "matches": matches[:5],  # 只显示前 5 个
            },
        )

    except Exception as e:
        logger.error(
            f"[resolve_fuzzy_param] Failed to resolve fuzzy param '{param_name}': {e}",
            exc_info=True,
        )
        return ToolResult(
            success=False,
            error=f"解析模糊参数失败: {str(e)}",
            payload={"param_name": param_name, "user_input": user_input},
        )


async def adapter_request_confirmation(
    *,
    db: AsyncSession,
    conversation: Any,
    project_id: Optional[int],
    action: str,
    description: str,
    risk_level: str,
    impact_summary: Dict[str, Any],
    **kwargs,
) -> ToolResult:
    """请求用户确认高风险操作。

    Agent 在执行高风险操作（如删除数据源、发布到生产）前，调用此工具请求用户确认。

    Args:
        action: 操作名称（如 "delete_datasource", "publish_to_production"）
        description: 操作描述（自然语言）
        risk_level: 风险等级（"high" / "medium" / "low"）
        impact_summary: 影响摘要，包含操作的具体影响

    Returns:
        ToolResult，包含用户的确认结果（approved / rejected）
    """
    confirmation_request = {
        "type": "confirmation_required",
        "action": action,
        "description": description,
        "risk_level": risk_level,
        "impact_summary": impact_summary,
        "timestamp": None,
    }

    logger.info(
        f"[request_confirmation] Agent requesting confirmation for action '{action}' "
        f"(risk: {risk_level})"
    )

    try:
        # 使用 interrupt() 暂停执行，等待用户确认
        user_decision = interrupt(confirmation_request)

        approved = user_decision.get("approved", False)

        logger.info(
            f"[request_confirmation] User decision for action '{action}': "
            f"{'approved' if approved else 'rejected'}"
        )

        return ToolResult(
            success=True,
            payload={
                "action": action,
                "approved": approved,
                "user_comment": user_decision.get("comment", ""),
            },
            summary=f"用户{'同意' if approved else '拒绝'}了操作: {action}",
            display={
                "type": "confirmation_result",
                "approved": approved,
            },
        )

    except GraphBubbleUp:
        raise
    except Exception as e:
        logger.error(
            f"[request_confirmation] Failed to get user confirmation for action '{action}': {e}",
            exc_info=True,
        )
        return ToolResult(
            success=False,
            error=f"获取用户确认失败: {str(e)}",
            payload={"action": action},
        )
