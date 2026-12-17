"""
进化事件触发机制

实现三种触发器：
1. RuleFailureTrigger - 规则连续失败触发器
2. FeedbackAccumulationTrigger - 反馈累积触发器
"""
import asyncio
import uuid
from datetime import datetime
from typing import Dict, List, Optional, Any
from collections import defaultdict, deque
from dataclasses import dataclass, field

from sqlalchemy import select, func, and_, desc
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal
from app.models.memory import FeedbackModel, EvolutionLog
from app.log_config import get_logger
from services.evolution_service import (
    feedback_collector,
    pattern_recognizer,
    rule_optimizer,
    evolution_monitor,
    EvolutionType,
    FeedbackType,
    Pattern,
    PatternType
)

logger = get_logger(__name__)


@dataclass
class RuleExecutionRecord:
    """规则执行记录"""
    rule_id: str
    success: bool
    timestamp: datetime
    error_message: Optional[str] = None
    context: Dict[str, Any] = field(default_factory=dict)


class RuleFailureTrigger:
    """规则连续失败触发器
    
    当某个规则连续失败 N 次（默认 N=3），触发规则优化建议
    """
    
    def __init__(self, failure_threshold: int = 3):
        self.failure_threshold = failure_threshold
        # 记录每个规则的最近执行历史（使用 deque 限制长度）
        self._execution_history: Dict[str, deque] = defaultdict(lambda: deque(maxlen=10))
        self._triggered_rules: set = set()  # 已触发的规则，避免重复触发
        
    async def record_execution(
        self,
        rule_id: str,
        success: bool,
        error_message: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None
    ):
        """记录规则执行结果"""
        record = RuleExecutionRecord(
            rule_id=rule_id,
            success=success,
            timestamp=datetime.now(),
            error_message=error_message,
            context=context or {}
        )
        
        self._execution_history[rule_id].append(record)
        
        # 检查是否触发优化
        if not success:
            await self._check_and_trigger(rule_id)
    
    async def _check_and_trigger(self, rule_id: str):
        """检查是否需要触发优化"""
        history = self._execution_history[rule_id]
        
        # 检查最近的 N 次执行
        recent_executions = list(history)[-self.failure_threshold:]
        
        if len(recent_executions) < self.failure_threshold:
            return
        
        # 检查是否连续失败
        consecutive_failures = all(not record.success for record in recent_executions)
        
        if consecutive_failures and rule_id not in self._triggered_rules:
            logger.warning(
                f"[RuleFailureTrigger] Rule {rule_id} failed {self.failure_threshold} times consecutively, triggering optimization"
            )
            
            # 标记为已触发
            self._triggered_rules.add(rule_id)
            
            # 触发优化
            await self._trigger_optimization(rule_id, recent_executions)
    
    async def _trigger_optimization(self, rule_id: str, failed_executions: List[RuleExecutionRecord]):
        """触发规则优化"""
        try:
            # 收集失败信息
            error_messages = [
                record.error_message for record in failed_executions 
                if record.error_message
            ]
            
            # 创建反馈
            feedback_content = f"规则 {rule_id} 连续失败 {len(failed_executions)} 次。错误信息: {'; '.join(error_messages[:3])}"
            
            feedback_id = await feedback_collector.collect(
                object_type="rule",
                object_id=rule_id,
                feedback_type=FeedbackType.SYSTEM,
                content=feedback_content,
                score=0.0,
                sentiment=None,
                context={
                    "trigger": "consecutive_failure",
                    "failure_count": len(failed_executions),
                    "error_messages": error_messages
                }
            )
            
            # 识别失败模式
            from services.evolution_service import Feedback, FeedbackSentiment
            feedback_obj = Feedback(
                feedback_id=feedback_id,
                feedback_type=FeedbackType.SYSTEM,
                object_type="rule",
                object_id=rule_id,
                content=feedback_content,
                sentiment=FeedbackSentiment.NEGATIVE,
                score=0.0,
                context={
                    "trigger": "consecutive_failure",
                    "failure_count": len(failed_executions)
                },
                created_at=datetime.now()
            )
            
            pattern = await pattern_recognizer.recognize(feedback_obj)
            
            # 生成优化建议
            rule_updates = await rule_optimizer.optimize(pattern)
            
            # 记录进化日志
            await evolution_monitor.record_evolution(
                evolution_type=EvolutionType.RULE_UPDATE,
                description=f"规则 {rule_id} 连续失败 {len(failed_executions)} 次，触发优化建议",
                before_state={
                    "rule_id": rule_id,
                    "consecutive_failures": len(failed_executions),
                    "error_messages": error_messages
                },
                after_state={
                    "optimization_suggestions": [
                        {
                            "update_type": update.update_type,
                            "reason": update.reason
                        }
                        for update in rule_updates
                    ]
                },
                trigger="consecutive_failure"
            )
            
            logger.info(
                f"[RuleFailureTrigger] Generated {len(rule_updates)} optimization suggestions for rule {rule_id}"
            )
            
        except Exception as e:
            logger.error(f"[RuleFailureTrigger] Failed to trigger optimization for rule {rule_id}: {e}")
    
    def reset_trigger(self, rule_id: str):
        """重置规则的触发状态（例如规则被修复后）"""
        self._triggered_rules.discard(rule_id)
        if rule_id in self._execution_history:
            self._execution_history[rule_id].clear()
    
    def get_failure_stats(self) -> Dict[str, Any]:
        """获取失败统计"""
        stats = {}
        for rule_id, history in self._execution_history.items():
            recent = list(history)[-self.failure_threshold:]
            failure_count = sum(1 for r in recent if not r.success)
            stats[rule_id] = {
                "total_executions": len(history),
                "recent_failures": failure_count,
                "is_triggered": rule_id in self._triggered_rules
            }
        return stats


class FeedbackAccumulationTrigger:
    """反馈累积触发器
    
    当反馈累积到一定数量（默认 50 条），触发模式识别
    """
    
    def __init__(self, accumulation_threshold: int = 50):
        self.accumulation_threshold = accumulation_threshold
        self._last_check_time = datetime.now()
        self._last_processed_count = 0
    
    async def check_and_trigger(self):
        """检查反馈累积并触发模式识别"""
        try:
            async with AsyncSessionLocal() as session:
                # 统计未处理的反馈数量
                result = await session.execute(
                    select(func.count(FeedbackModel.id))
                    .where(FeedbackModel.is_processed == False)
                )
                unprocessed_count = result.scalar() or 0
                
                # 检查是否达到阈值
                new_feedbacks = unprocessed_count - self._last_processed_count
                
                if unprocessed_count >= self.accumulation_threshold:
                    logger.info(
                        f"[FeedbackAccumulationTrigger] Accumulated {unprocessed_count} unprocessed feedbacks, triggering pattern recognition"
                    )
                    
                    await self._trigger_pattern_recognition(session, unprocessed_count)
                    
                    self._last_processed_count = 0  # 重置计数
                    self._last_check_time = datetime.now()
                else:
                    logger.debug(
                        f"[FeedbackAccumulationTrigger] Current unprocessed feedbacks: {unprocessed_count}/{self.accumulation_threshold}"
                    )
                    self._last_processed_count = unprocessed_count
                    
        except Exception as e:
            logger.error(f"[FeedbackAccumulationTrigger] Failed to check feedback accumulation: {e}")
    
    async def _trigger_pattern_recognition(self, session: AsyncSession, feedback_count: int):
        """触发模式识别"""
        try:
            # 获取未处理的反馈
            result = await session.execute(
                select(FeedbackModel)
                .where(FeedbackModel.is_processed == False)
                .order_by(desc(FeedbackModel.created_at))
                .limit(self.accumulation_threshold)
            )
            feedbacks_db = result.scalars().all()
            
            # 转换为 Feedback 对象
            from services.evolution_service import Feedback, FeedbackSentiment
            feedbacks = []
            for fb in feedbacks_db:
                feedbacks.append(Feedback(
                    feedback_id=fb.feedback_id,
                    feedback_type=FeedbackType(fb.feedback_type),
                    object_type=fb.object_type,
                    object_id=fb.object_id,
                    content=fb.content,
                    sentiment=FeedbackSentiment(fb.sentiment) if fb.sentiment else FeedbackSentiment.NEUTRAL,
                    score=fb.score or 0.0,
                    context=fb.context or {},
                    created_at=fb.created_at
                ))
            
            # 识别模式
            patterns = await pattern_recognizer.recognize_from_feedbacks(feedbacks)
            
            logger.info(f"[FeedbackAccumulationTrigger] Recognized {len(patterns)} patterns from {len(feedbacks)} feedbacks")
            
            # 记录识别到的模式
            for pattern in patterns:
                await self._record_pattern(session, pattern)
            
            # 标记反馈为已处理
            for fb in feedbacks_db:
                fb.is_processed = True
                fb.processed_at = datetime.now()
            
            await session.commit()
            
            # 记录进化日志
            await evolution_monitor.record_evolution(
                evolution_type=EvolutionType.THRESHOLD_ADJUST,
                description=f"从 {len(feedbacks)} 条反馈中识别出 {len(patterns)} 个模式",
                before_state={
                    "unprocessed_feedbacks": feedback_count,
                    "processed_feedbacks": len(feedbacks)
                },
                after_state={
                    "patterns_identified": len(patterns),
                    "pattern_types": {
                        "success": sum(1 for p in patterns if p.pattern_type == PatternType.SUCCESS),
                        "failure": sum(1 for p in patterns if p.pattern_type == PatternType.FAILURE),
                        "warning": sum(1 for p in patterns if p.pattern_type == PatternType.WARNING)
                    }
                },
                trigger="feedback_accumulation"
            )
            
        except Exception as e:
            logger.error(f"[FeedbackAccumulationTrigger] Failed to trigger pattern recognition: {e}")
            await session.rollback()
    
    async def _record_pattern(self, session: AsyncSession, pattern: Pattern):
        """记录识别到的模式到进化日志"""
        try:
            log = EvolutionLog(
                log_id=f"evo_{uuid.uuid4().hex[:12]}",
                evolution_type="pattern_recognition",
                trigger="feedback_accumulation",
                description=f"识别到{pattern.pattern_type.value}模式: {pattern.description}",
                before_state={},
                after_state={
                    "pattern_id": pattern.pattern_id,
                    "pattern_type": pattern.pattern_type.value,
                    "description": pattern.description,
                    "features": pattern.features,
                    "frequency": pattern.frequency,
                    "confidence": pattern.confidence,
                    "issues": pattern.issues
                },
                status="completed",
                created_at=datetime.now(),
                completed_at=datetime.now()
            )
            session.add(log)
            
        except Exception as e:
            logger.error(f"[FeedbackAccumulationTrigger] Failed to record pattern: {e}")


class EvolutionTriggerManager:
    """进化触发管理器
    
    统一管理所有触发器
    """
    
    def __init__(
        self,
        rule_failure_threshold: int = 3,
        feedback_accumulation_threshold: int = 50
    ):
        self.rule_failure_trigger = RuleFailureTrigger(rule_failure_threshold)
        self.feedback_accumulation_trigger = FeedbackAccumulationTrigger(feedback_accumulation_threshold)
        
        self._scheduler = None
        self._is_running = False
    
    async def record_rule_execution(
        self,
        rule_id: str,
        success: bool,
        error_message: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None
    ):
        """记录规则执行（供外部调用）"""
        await self.rule_failure_trigger.record_execution(
            rule_id=rule_id,
            success=success,
            error_message=error_message,
            context=context
        )
    
    async def check_feedback_accumulation(self):
        """检查反馈累积（供外部调用）"""
        await self.feedback_accumulation_trigger.check_and_trigger()
    
    def start_scheduler(self):
        """启动定时任务调度器"""
        if self._is_running:
            logger.warning("[EvolutionTriggerManager] Scheduler already running")
            return
        
        try:
            from apscheduler.schedulers.asyncio import AsyncIOScheduler
            from apscheduler.triggers.interval import IntervalTrigger
            
            self._scheduler = AsyncIOScheduler()
            
            # 每小时检查一次反馈累积
            self._scheduler.add_job(
                self.feedback_accumulation_trigger.check_and_trigger,
                trigger=IntervalTrigger(hours=1),
                id='feedback_accumulation_check',
                name='Hourly Feedback Accumulation Check',
                replace_existing=True
            )
            
            self._scheduler.start()
            self._is_running = True
            
            logger.info("[EvolutionTriggerManager] Scheduler started successfully")
            
        except ImportError:
            logger.warning(
                "[EvolutionTriggerManager] APScheduler not installed, scheduled tasks disabled. "
                "Install with: pip install apscheduler"
            )
        except Exception as e:
            logger.error(f"[EvolutionTriggerManager] Failed to start scheduler: {e}")
    
    def stop_scheduler(self):
        """停止定时任务调度器"""
        if self._scheduler and self._is_running:
            self._scheduler.shutdown()
            self._is_running = False
            logger.info("[EvolutionTriggerManager] Scheduler stopped")
    
    def get_status(self) -> Dict[str, Any]:
        """获取触发器状态"""
        return {
            "scheduler_running": self._is_running,
            "rule_failure_stats": self.rule_failure_trigger.get_failure_stats(),
            "feedback_accumulation_threshold": self.feedback_accumulation_trigger.accumulation_threshold,
            "last_feedback_check": self.feedback_accumulation_trigger._last_check_time.isoformat(),
        }


# 全局实例
evolution_trigger_manager = EvolutionTriggerManager(
    rule_failure_threshold=3,
    feedback_accumulation_threshold=50
)
