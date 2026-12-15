"""规则引擎"""
import asyncio
from typing import Dict, Any, List, Optional, Callable
from dataclasses import dataclass, field
from enum import Enum
from datetime import datetime
import uuid
from app.log_config import get_logger
from services.memory.persistent_store import MemoryDimension

logger = get_logger(__name__)


class RuleType(Enum):
    """规则类型"""
    HARD = "hard"   # 强约束、校验、拦截
    SOFT = "soft"   # 建议、补充判断、可调整策略
    GATE = "gate"   # 放行、阻塞、人工复核门禁


RULE_TYPE_ALIASES = {
    RuleType.HARD: {"hard", "validation", "quality"},
    RuleType.SOFT: {"soft", "business", "transformation"},
    RuleType.GATE: {"gate", "orchestration"},
}


def normalize_rule_type_value(value: Any, default: RuleType = RuleType.SOFT) -> RuleType:
    """兼容历史规则类型，统一收口为 hard/soft/gate。"""
    if isinstance(value, RuleType):
        return value

    raw = str(value or "").strip().lower()
    for canonical, aliases in RULE_TYPE_ALIASES.items():
        if raw in aliases:
            return canonical
    return default


class RuleStatus(Enum):
    """规则状态"""
    ACTIVE = "active"
    INACTIVE = "inactive"
    DEPRECATED = "deprecated"


@dataclass
class Rule:
    """规则"""
    rule_id: str
    rule_type: RuleType
    name: str
    description: str

    # 条件
    condition: str                       # DSL 表达式
    condition_schema: Dict[str, Any]    # 条件模式

    # 动作
    action: str                        # 执行动作
    action_params: Dict[str, Any]      # 动作参数
    action_schema: Dict[str, Any]     # 动作模式

    # 维度
    dimension: MemoryDimension

    # 元数据
    priority: int = 0
    tags: List[str] = field(default_factory=list)
    version: str = "1.0.0"

    # 状态
    is_active: bool = True
    status: RuleStatus = RuleStatus.ACTIVE

    # 统计
    execution_count: int = 0
    success_count: int = 0
    failure_count: int = 0

    # 时间
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)

    @property
    def success_rate(self) -> float:
        """成功率"""
        if self.execution_count == 0:
            return 0.0
        return self.success_count / self.execution_count


@dataclass
class RuleContext:
    """规则执行上下文"""
    # 实体信息
    user_id: Optional[int] = None
    project_id: Optional[int] = None

    # 当前数据
    current_data: Dict[str, Any] = field(default_factory=dict)

    # 历史数据
    history: List[Dict[str, Any]] = field(default_factory=list)

    # 关联资源
    resources: Dict[str, Any] = field(default_factory=dict)

    # 执行选项
    dry_run: bool = False
    skip_validation: bool = False

    # 元数据
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class RuleResult:
    """规则执行结果"""
    rule_id: str
    rule_name: str
    rule_type: RuleType

    # 执行状态
    condition_met: bool
    executed: bool
    success: bool

    # 结果
    action_result: Optional[Any] = None
    output_data: Optional[Dict[str, Any]] = None

    # 错误
    error: Optional[str] = None
    error_details: Optional[Dict[str, Any]] = None

    # 统计
    execution_time_ms: float = 0.0

    @staticmethod
    def aggregate(results: List["RuleResult"]) -> "RuleResult":
        """聚合多个结果"""
        if not results:
            return RuleResult(
                rule_id="",
                rule_name="aggregate",
                rule_type=RuleType.SOFT,
                condition_met=False,
                executed=False,
                success=False
            )

        return RuleResult(
            rule_id="aggregate",
            rule_name=f"聚合结果 ({len(results)} 条规则)",
            rule_type=RuleType.SOFT,
            condition_met=all(r.condition_met for r in results),
            executed=True,
            success=all(r.success for r in results),
            output_data={
                "individual_results": [
                    {
                        "rule_id": r.rule_id,
                        "rule_name": r.rule_name,
                        "condition_met": r.condition_met,
                        "success": r.success,
                        "error": r.error
                    }
                    for r in results
                ],
                "total_rules": len(results),
                "successful_rules": sum(1 for r in results if r.success),
                "failed_rules": sum(1 for r in results if not r.success)
            }
        )


class RuleEngine:
    """规则引擎

    支持：
    1. 多类型规则（hard、soft、gate）
    2. 多维度规则（系统、个人、项目）
    3. 规则优先级
    4. 规则链式执行
    5. 规则执行统计
    """

    def __init__(self):
        self._rules: Dict[str, Rule] = {}
        self._rules_by_type: Dict[RuleType, Dict[str, str]] = {
            rt: {} for rt in RuleType
        }
        self._rules_by_dimension: Dict[MemoryDimension, Dict[str, str]] = {
            md: {} for md in MemoryDimension
        }
        self._action_handlers: Dict[str, Callable] = {}
        self._lock = asyncio.Lock()
        logger.info("RuleEngine initialized")

    def register_action_handler(self, action_name: str, handler: Callable):
        """注册动作处理器

        Args:
            action_name: 动作名称
            handler: 处理函数 async def handler(params, context) -> Any
        """
        self._action_handlers[action_name] = handler
        logger.info(f"Registered action handler: {action_name}")

    def add_rule(self, rule: Rule) -> str:
        """添加规则

        Args:
            rule: 规则对象

        Returns:
            规则 ID
        """
        if not rule.rule_id:
            rule.rule_id = str(uuid.uuid4())

        self._rules[rule.rule_id] = rule
        self._rules_by_type[rule.rule_type][rule.rule_id] = rule.rule_id
        self._rules_by_dimension[rule.dimension][rule.rule_id] = rule.rule_id

        logger.info(f"Added rule: {rule.rule_id} ({rule.name})")
        return rule.rule_id

    def get_rule(self, rule_id: str) -> Optional[Rule]:
        """获取规则"""
        return self._rules.get(rule_id)

    def get_rules(
        self,
        rule_type: Optional[RuleType] = None,
        dimension: Optional[MemoryDimension] = None,
        active_only: bool = True
    ) -> List[Rule]:
        """获取规则列表"""
        rules = list(self._rules.values())

        if rule_type:
            rules = [r for r in rules if r.rule_type == rule_type]

        if dimension:
            rules = [r for r in rules if r.dimension == dimension]

        if active_only:
            rules = [r for r in rules if r.is_active and r.status == RuleStatus.ACTIVE]

        # 按优先级排序
        rules.sort(key=lambda r: r.priority, reverse=True)

        return rules

    async def evaluate(
        self,
        context: RuleContext,
        rules: Optional[List[Rule]] = None,
        rule_ids: Optional[List[str]] = None,
    ) -> List[RuleResult]:
        """评估规则

        Args:
            context: 执行上下文
            rules: 指定规则列表
            rule_ids: 指定规则 ID 列表

        Returns:
            规则执行结果列表
        """
        # 确定要执行的规则
        if rules:
            target_rules = rules
        elif rule_ids:
            target_rules = [self._rules[rid] for rid in rule_ids if rid in self._rules]
        else:
            # 获取所有适用的规则
            # 规则收口为 system / project 两层（user 仅作软偏好，不在此处建模）
            dimension = MemoryDimension.SYSTEM
            if context.project_id:
                dimension = MemoryDimension.PROJECT

            target_rules = self.get_rules(dimension=dimension)

        results = []

        for rule in target_rules:
            result = await self._execute_rule(rule, context)
            results.append(result)

        return results

    async def evaluate_rule(self, rule: Any, context: Dict[str, Any]) -> Dict[str, Any]:
        """兼容旧 API 的单条规则评估入口。"""
        normalized_rule = self._coerce_rule(rule)
        results = await self.evaluate(
            context=self._coerce_context(context),
            rules=[normalized_rule],
        )
        result = results[0] if results else None
        return self._result_to_payload(result)

    async def evaluate_rules(self, rules: List[Any], context: Dict[str, Any]) -> List[Dict[str, Any]]:
        """兼容旧 API 的批量规则评估入口。"""
        normalized_rules = [self._coerce_rule(rule) for rule in rules]
        results = await self.evaluate(
            context=self._coerce_context(context),
            rules=normalized_rules,
        )
        return [self._result_to_payload(item) for item in results]

    def _coerce_context(self, context: Dict[str, Any]) -> RuleContext:
        """将 dict 上下文转换为 RuleContext。"""
        return RuleContext(
            user_id=context.get("user_id"),
            project_id=context.get("project_id"),
            current_data=dict(context.get("current_data") or context.get("data") or {}),
            history=list(context.get("history") or []),
            resources=dict(context.get("resources") or {}),
            dry_run=bool(context.get("dry_run", False)),
            skip_validation=bool(context.get("skip_validation", False)),
            metadata=dict(context.get("metadata") or {}),
        )

    def _coerce_rule(self, rule: Any) -> Rule:
        """兼容 ORM 规则对象，转换为引擎内部 Rule。"""
        if isinstance(rule, Rule):
            return rule

        rule_type_raw = getattr(rule, "rule_type", RuleType.SOFT.value)
        dimension_raw = getattr(rule, "dimension", MemoryDimension.SYSTEM.value)
        status_raw = getattr(rule, "status", RuleStatus.ACTIVE.value)

        rule_type = normalize_rule_type_value(rule_type_raw, default=RuleType.SOFT)

        try:
            dimension = (
                dimension_raw
                if isinstance(dimension_raw, MemoryDimension)
                else MemoryDimension(str(dimension_raw))
            )
        except ValueError:
            dimension = MemoryDimension.SYSTEM

        try:
            status = status_raw if isinstance(status_raw, RuleStatus) else RuleStatus(str(status_raw))
        except ValueError:
            status = RuleStatus.ACTIVE

        return Rule(
            rule_id=str(getattr(rule, "rule_id", "")),
            rule_type=rule_type,
            name=str(getattr(rule, "name", "") or ""),
            description=str(getattr(rule, "description", "") or ""),
            condition=str(getattr(rule, "condition", "") or "True"),
            condition_schema=dict(getattr(rule, "condition_schema", {}) or {}),
            action=str(getattr(rule, "action", "") or ""),
            action_params=dict(getattr(rule, "action_params", {}) or {}),
            action_schema=dict(getattr(rule, "action_schema", {}) or {}),
            dimension=dimension,
            priority=int(getattr(rule, "priority", 0) or 0),
            tags=list(getattr(rule, "tags", []) or []),
            version=str(getattr(rule, "version", "1.0.0") or "1.0.0"),
            is_active=bool(getattr(rule, "is_active", True)),
            status=status,
            execution_count=int(getattr(rule, "execution_count", 0) or 0),
            success_count=int(getattr(rule, "success_count", 0) or 0),
            failure_count=int(getattr(rule, "failure_count", 0) or 0),
        )

    def _result_to_payload(self, result: Optional[RuleResult]) -> Dict[str, Any]:
        """统一返回旧接口需要的字典格式。"""
        if result is None:
            return {
                "matched": False,
                "executed": False,
                "success": False,
                "error": "no_result",
            }
        return {
            "rule_id": result.rule_id,
            "rule_name": result.rule_name,
            "rule_type": result.rule_type.value if hasattr(result.rule_type, "value") else result.rule_type,
            "matched": result.condition_met,
            "executed": result.executed,
            "success": result.success,
            "action_result": result.action_result,
            "output_data": result.output_data,
            "error": result.error,
            "error_details": result.error_details,
            "execution_time_ms": result.execution_time_ms,
        }

    async def _execute_rule(
        self,
        rule: Rule,
        context: RuleContext
    ) -> RuleResult:
        """执行单条规则"""
        start_time = datetime.now()

        try:
            # 1. 检查条件
            condition_met = await self._check_condition(rule, context)

            if not condition_met:
                rule.execution_count += 1
                return RuleResult(
                    rule_id=rule.rule_id,
                    rule_name=rule.name,
                    rule_type=rule.rule_type,
                    condition_met=False,
                    executed=False,
                    success=True  # 条件不满足不算失败
                )

            # 2. 执行动作
            if context.dry_run:
                action_result = {"dry_run": True, "would_execute": rule.action}
                success = True
                error = None
            else:
                action_result, success, error = await self._execute_action(rule, context)

            # 3. 更新统计
            rule.execution_count += 1
            if success:
                rule.success_count += 1
            else:
                rule.failure_count += 1

            # 4. 通知进化触发器
            await self._notify_evolution_trigger(rule.rule_id, success, error)

            execution_time = (datetime.now() - start_time).total_seconds() * 1000

            return RuleResult(
                rule_id=rule.rule_id,
                rule_name=rule.name,
                rule_type=rule.rule_type,
                condition_met=True,
                executed=True,
                success=success,
                action_result=action_result,
                error=error,
                execution_time_ms=execution_time
            )

        except Exception as e:
            logger.exception(f"Rule execution failed: {rule.rule_id}")
            rule.execution_count += 1
            rule.failure_count += 1

            # 通知进化触发器
            await self._notify_evolution_trigger(rule.rule_id, False, str(e))

            return RuleResult(
                rule_id=rule.rule_id,
                rule_name=rule.name,
                rule_type=rule.rule_type,
                condition_met=False,
                executed=True,
                success=False,
                error=str(e),
                error_details={"exception_type": type(e).__name__},
                execution_time_ms=(datetime.now() - start_time).total_seconds() * 1000
            )

    async def _check_condition(
        self,
        rule: Rule,
        context: RuleContext
    ) -> bool:
        """检查规则条件"""
        from services.rules.dsl import rule_dsl

        try:
            return await rule_dsl.evaluate_condition(
                condition=rule.condition,
                context=context
            )
        except Exception as e:
            logger.warning(f"Condition evaluation failed for {rule.rule_id}: {e}")
            return False

    async def _execute_action(
        self,
        rule: Rule,
        context: RuleContext
    ) -> tuple:
        """执行规则动作"""
        # 查找动作处理器
        handler = self._action_handlers.get(rule.action)

        if not handler:
            return None, False, f"No handler for action: {rule.action}"

        try:
            result = await handler(rule.action_params, context)
            return result, True, None
        except Exception as e:
            return None, False, str(e)

    async def _notify_evolution_trigger(
        self,
        rule_id: str,
        success: bool,
        error_message: Optional[str] = None
    ):
        """通知进化触发器规则执行结果"""
        try:
            from services.evolution_triggers import evolution_trigger_manager
            await evolution_trigger_manager.record_rule_execution(
                rule_id=rule_id,
                success=success,
                error_message=error_message
            )
        except Exception as e:
            # 不影响规则执行，只记录日志
            logger.debug(f"Failed to notify evolution trigger for rule {rule_id}: {e}")

    def validate_rule(self, rule: Rule) -> tuple:
        """验证规则定义"""
        errors = []

        # 检查必要字段
        if not rule.name:
            errors.append("Rule name is required")

        if not rule.condition:
            errors.append("Rule condition is required")

        if not rule.action:
            errors.append("Rule action is required")

        # 检查动作处理器
        if rule.action not in self._action_handlers:
            errors.append(f"No handler registered for action: {rule.action}")

        return len(errors) == 0, errors

    def update_rule(
        self,
        rule_id: str,
        updates: Dict[str, Any]
    ) -> Optional[Rule]:
        """更新规则"""
        rule = self._rules.get(rule_id)
        if not rule:
            return None

        for key, value in updates.items():
            if hasattr(rule, key):
                setattr(rule, key, value)

        rule.updated_at = datetime.now()

        return rule

    def delete_rule(self, rule_id: str, soft: bool = True) -> bool:
        """删除规则"""
        rule = self._rules.get(rule_id)
        if not rule:
            return False

        if soft:
            rule.is_active = False
            rule.status = RuleStatus.DEPRECATED
        else:
            self._rules.pop(rule_id, None)
            self._rules_by_type[rule.rule_type].pop(rule_id, None)
            self._rules_by_dimension[rule.dimension].pop(rule_id, None)

        return True

    def get_stats(self) -> Dict[str, Any]:
        """获取规则统计"""
        total_rules = len(self._rules)
        active_rules = sum(1 for r in self._rules.values() if r.is_active)

        by_type = {}
        for rt in RuleType:
            rules = self._rules_by_type[rt]
            by_type[rt.value] = {
                "total": len(rules),
                "active": sum(1 for r in rules.values() if self._rules[r].is_active)
            }

        by_dimension = {}
        for md in MemoryDimension:
            rules = self._rules_by_dimension[md]
            by_dimension[md.value] = {
                "total": len(rules),
                "active": sum(1 for r in rules.values() if self._rules[r].is_active)
            }

        return {
            "total_rules": total_rules,
            "active_rules": active_rules,
            "by_type": by_type,
            "by_dimension": by_dimension,
            "action_handlers": list(self._action_handlers.keys())
        }


# 全局实例
rule_engine = RuleEngine()


# 注册默认动作处理器
async def default_validate_handler(params: Dict, context: RuleContext) -> Dict:
    """默认验证处理器"""
    field = params.get("field")
    expected_type = params.get("type")

    value = context.current_data.get(field)

    if expected_type == "required" and not value:
        raise ValueError(f"Field {field} is required")

    if expected_type == "string" and value and not isinstance(value, str):
        raise TypeError(f"Field {field} must be a string")

    if expected_type == "number" and value and not isinstance(value, (int, float)):
        raise TypeError(f"Field {field} must be a number")

    return {"valid": True, "field": field}


async def default_transform_handler(params: Dict, context: RuleContext) -> Any:
    """默认转换处理器"""
    field = params.get("field")
    transform = params.get("transform", "uppercase")

    value = context.current_data.get(field)

    if transform == "uppercase":
        return str(value).upper() if value else value
    elif transform == "lowercase":
        return str(value).lower() if value else value
    elif transform == "trim":
        return str(value).strip() if value else value
    else:
        return value


async def default_notify_handler(params: Dict, context: RuleContext) -> Dict:
    """默认通知处理器"""
    message = params.get("message", "Notification")
    channel = params.get("channel", "log")

    logger.info(f"Notification [{channel}]: {message}")

    return {"sent": True, "channel": channel, "message": message}


# 注册默认处理器
rule_engine.register_action_handler("validate", default_validate_handler)
rule_engine.register_action_handler("transform", default_transform_handler)
rule_engine.register_action_handler("notify", default_notify_handler)
