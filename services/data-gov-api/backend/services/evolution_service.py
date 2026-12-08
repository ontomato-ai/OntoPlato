"""
自我进化机制服务

组件：
1. FeedbackCollector - 反馈收集器
2. PatternRecognizer - 模式识别器
3. RuleOptimizer - 规则优化器
4. EvolutionMonitor - 进化监控
"""
import asyncio
import uuid
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any, Tuple
from dataclasses import dataclass, field
from enum import Enum
from collections import defaultdict
import json

from sqlalchemy import select, func, and_, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal
from app.models.memory import FeedbackModel, SuccessCaseModel, FailureExperienceModel, EvolutionLog
from app.log_config import get_logger

logger = get_logger(__name__)


class FeedbackType(str, Enum):
    """反馈类型"""
    HUMAN = "human"      # 人工反馈
    AUTO = "auto"        # 自动评估
    SYSTEM = "system"    # 系统反馈


class FeedbackSentiment(str, Enum):
    """反馈情感"""
    POSITIVE = "positive"
    NEGATIVE = "negative"
    NEUTRAL = "neutral"


class PatternType(str, Enum):
    """模式类型"""
    SUCCESS = "success"      # 成功模式
    FAILURE = "failure"      # 失败模式
    WARNING = "warning"      # 警告模式


class EvolutionType(str, Enum):
    """进化类型"""
    RULE_ADD = "rule_add"
    RULE_UPDATE = "rule_update"
    RULE_DELETE = "rule_delete"
    THRESHOLD_ADJUST = "threshold_adjust"


@dataclass
class Feedback:
    """反馈数据"""
    feedback_id: str
    feedback_type: FeedbackType
    object_type: str  # task, model, rule, memory
    object_id: str
    content: str
    sentiment: FeedbackSentiment
    score: float  # 0-1
    context: Dict[str, Any]
    created_at: datetime


@dataclass
class Pattern:
    """识别出的模式"""
    pattern_id: str
    pattern_type: PatternType
    description: str
    features: List[str] = field(default_factory=list)
    issues: List[str] = field(default_factory=list)
    frequency: int = 1
    confidence: float = 0.0
    examples: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class RuleUpdate:
    """规则更新"""
    rule_id: str
    update_type: str  # add, update, delete
    new_value: Optional[Dict[str, Any]] = None
    old_value: Optional[Dict[str, Any]] = None
    reason: str = ""


@dataclass
class EvolutionReport:
    """进化报告"""
    date: datetime
    feedbacks_processed: int
    patterns_identified: int
    rules_added: int
    rules_updated: int
    memories_merged: int
    memories_pruned: int
    improvement_score: float


class FeedbackCollector:
    """反馈收集器

    从多个来源收集反馈：
    1. 人工反馈（用户审核结果）
    2. 自动评估（质量分数）
    3. 执行日志（错误信息）
    """

    def __init__(self):
        self._feedback_sources: Dict[str, Any] = {}

    def register_source(self, name: str, source: Any):
        """注册反馈源"""
        self._feedback_sources[name] = source

    async def collect(
        self,
        object_type: str,
        object_id: str,
        feedback_type: FeedbackType,
        content: str,
        score: Optional[float] = None,
        sentiment: Optional[FeedbackSentiment] = None,
        context: Optional[Dict[str, Any]] = None,
        user_id: Optional[int] = None,
        project_id: Optional[int] = None
    ) -> str:
        """收集并存储反馈"""
        feedback_id = f"fb_{uuid.uuid4().hex[:12]}"

        async with AsyncSessionLocal() as session:
            # 自动推断情感
            if sentiment is None and content:
                sentiment = self._infer_sentiment(content)
            if score is None and sentiment:
                score = 1.0 if sentiment == FeedbackSentiment.POSITIVE else 0.0

            feedback = FeedbackModel(
                feedback_id=feedback_id,
                feedback_type=feedback_type.value,
                source="system",
                object_type=object_type,
                object_id=object_id,
                content=content,
                sentiment=sentiment.value if sentiment else None,
                score=score or 0.0,
                context=context or {},
                user_id=user_id,
                project_id=project_id
            )

            session.add(feedback)
            await session.commit()

            logger.info(f"Collected feedback: {feedback_id}, type={feedback_type.value}")
            return feedback_id

    async def collect_human_feedback(
        self,
        object_type: str,
        object_id: str,
        content: str,
        approved: bool,
        comment: str = "",
        user_id: Optional[int] = None,
        project_id: Optional[int] = None
    ) -> str:
        """收集人工反馈"""
        sentiment = FeedbackSentiment.POSITIVE if approved else FeedbackSentiment.NEGATIVE
        score = 1.0 if approved else 0.0

        full_content = f"{'批准' if approved else '拒绝'}"
        if comment:
            full_content += f": {comment}"

        return await self.collect(
            object_type=object_type,
            object_id=object_id,
            feedback_type=FeedbackType.HUMAN,
            content=full_content,
            score=score,
            sentiment=sentiment,
            context={"approved": approved, "comment": comment},
            user_id=user_id,
            project_id=project_id
        )

    async def collect_auto_feedback(
        self,
        object_type: str,
        object_id: str,
        quality_score: float,
        assessment_details: Dict[str, Any],
        project_id: Optional[int] = None
    ) -> str:
        """收集自动评估反馈"""
        sentiment = self._score_to_sentiment(quality_score)

        return await self.collect(
            object_type=object_type,
            object_id=object_id,
            feedback_type=FeedbackType.AUTO,
            content=f"质量评分: {quality_score:.1%}",
            score=quality_score,
            sentiment=sentiment,
            context=assessment_details,
            project_id=project_id
        )

    def _infer_sentiment(self, content: str) -> FeedbackSentiment:
        """从内容推断情感"""
        positive_keywords = ["好", "棒", "优秀", "通过", "正确", "准确", "完美", "ok", "ok", "good", "great", "approve"]
        negative_keywords = ["差", "错", "不通过", "错误", "失败", "问题", "不好", "bad", "wrong", "fail", "reject"]

        content_lower = content.lower()
        positive_count = sum(1 for kw in positive_keywords if kw in content_lower)
        negative_count = sum(1 for kw in negative_keywords if kw in content_lower)

        if positive_count > negative_count:
            return FeedbackSentiment.POSITIVE
        elif negative_count > positive_count:
            return FeedbackSentiment.NEGATIVE
        return FeedbackSentiment.NEUTRAL

    def _score_to_sentiment(self, score: float) -> FeedbackSentiment:
        """分数转情感"""
        if score >= 0.7:
            return FeedbackSentiment.POSITIVE
        elif score <= 0.3:
            return FeedbackSentiment.NEGATIVE
        return FeedbackSentiment.NEUTRAL

    async def get_recent_feedbacks(
        self,
        days: int = 7,
        feedback_type: Optional[FeedbackType] = None,
        object_type: Optional[str] = None,
        project_id: Optional[int] = None
    ) -> List[Feedback]:
        """获取最近的反馈"""
        cutoff = datetime.now() - timedelta(days=days)

        async with AsyncSessionLocal() as session:
            conditions = [
                FeedbackModel.created_at >= cutoff,
                FeedbackModel.is_processed == False
            ]

            if feedback_type:
                conditions.append(FeedbackModel.feedback_type == feedback_type.value)
            if object_type:
                conditions.append(FeedbackModel.object_type == object_type)
            if project_id:
                conditions.append(FeedbackModel.project_id == project_id)

            result = await session.execute(
                select(FeedbackModel)
                .where(and_(*conditions))
                .order_by(FeedbackModel.created_at.desc())
            )
            feedbacks = result.scalars().all()

            return [
                Feedback(
                    feedback_id=f.feedback_id,
                    feedback_type=FeedbackType(f.feedback_type),
                    object_type=f.object_type,
                    object_id=f.object_id,
                    content=f.content,
                    sentiment=FeedbackSentiment(f.sentiment) if f.sentiment else FeedbackSentiment.NEUTRAL,
                    score=f.score or 0.0,
                    context=f.context or {},
                    created_at=f.created_at
                )
                for f in feedbacks
            ]


class PatternRecognizer:
    """模式识别器

    从反馈中识别成功模式和失败模式。
    支持：
    1. 基于关键词的快速模式识别（fallback）
    2. LLM 驱动的深度模式分析（当 LLM 可用时）
    """

    SUCCESS_KEYWORDS = [
        "正确", "准确", "完整", "通过", "成功", "符合",
        "correct", "accurate", "complete", "pass", "success"
    ]

    FAILURE_KEYWORDS = [
        "错误", "失败", "不符合", "不规范", "重复", "缺失",
        "error", "fail", "incorrect", "duplicate", "missing"
    ]

    def __init__(self):
        self._pattern_cache: Dict[str, Pattern] = {}

    async def recognize(self, feedback: Feedback) -> Pattern:
        """识别反馈中的模式（优先使用 LLM）"""
        # 尝试 LLM 识别
        pattern = await self._recognize_with_llm(feedback)
        if pattern:
            self._pattern_cache[pattern.pattern_id] = pattern
            return pattern

        # Fallback: 基于关键词识别
        return await self._recognize_with_keywords(feedback)

    async def _recognize_with_llm(self, feedback: Feedback) -> Optional[Pattern]:
        """使用 LLM 进行深度模式识别"""
        try:
            prompt = f"""分析以下反馈，识别其中的模式：

反馈内容：{feedback.content}
反馈类型：{feedback.feedback_type.value}
对象类型：{feedback.object_type}
对象ID：{feedback.object_id}
情感：{feedback.sentiment.value}
评分：{feedback.score:.2f}

请返回 JSON 格式的模式分析：
{{
    "pattern_type": "success" 或 "failure",
    "description": "模式描述",
    "features": ["特征1", "特征2"],
    "root_cause": "根本原因（如果是失败模式）",
    "confidence": 0.0-1.0,
    "suggested_fix": "修复建议（如果是失败模式）"
}}

只返回 JSON，不要其他内容。"""

            from utils.llm.manager import LLMRequest, llm_manager

            response = await llm_manager.chat(LLMRequest(
                system_prompt="You are a data governance pattern analysis expert.",
                prompt=prompt,
                temperature=0.3,
                max_tokens=500,
                metadata={"scene": "default"},
            ))
            if not response.success:
                return None

            content = response.content.strip()
            # 提取 JSON
            if "```json" in content:
                content = content.split("```json")[1].split("```")[0]
            elif "```" in content:
                content = content.split("```")[1].split("```")[0]

            import json as _json
            data = _json.loads(content)

            pattern_type = PatternType.SUCCESS if data.get("pattern_type") == "success" else PatternType.FAILURE

            pattern = Pattern(
                pattern_id=f"pat_{uuid.uuid4().hex[:12]}",
                pattern_type=pattern_type,
                description=data.get("description", ""),
                features=data.get("features", []),
                issues=[data.get("root_cause")] if data.get("root_cause") else [],
                frequency=1,
                confidence=data.get("confidence", 0.7),
                examples=[{"feedback_id": feedback.feedback_id, "content": feedback.content}],
            )

            # 如果是失败模式，添加修复建议到 context
            if pattern_type == PatternType.FAILURE and data.get("suggested_fix"):
                pattern.issues.append(f"Suggested fix: {data['suggested_fix']}")

            logger.info(f"[PatternRecognizer] LLM recognized pattern: {pattern.pattern_id} ({pattern_type.value})")
            return pattern

        except Exception as e:
            logger.warning(f"[PatternRecognizer] LLM pattern recognition failed: {e}")
            return None

    async def _recognize_with_keywords(self, feedback: Feedback) -> Pattern:
        """基于关键词的模式识别（Fallback）"""
        pattern_id = f"pat_{uuid.uuid4().hex[:12]}"
        content = feedback.content.lower()

        success_matches = sum(1 for kw in self.SUCCESS_KEYWORDS if kw.lower() in content)
        failure_matches = sum(1 for kw in self.FAILURE_KEYWORDS if kw.lower() in content)

        if feedback.sentiment == FeedbackSentiment.POSITIVE or success_matches > failure_matches:
            pattern_type = PatternType.SUCCESS
            confidence = min(0.5 + success_matches * 0.1, 0.95)
        else:
            pattern_type = PatternType.FAILURE
            confidence = min(0.5 + failure_matches * 0.1, 0.95)

        pattern = Pattern(
            pattern_id=pattern_id,
            pattern_type=pattern_type,
            description=f"{pattern_type.value} pattern from feedback (keyword-based)",
            features=[f"sentiment: {feedback.sentiment.value}"],
            issues=[feedback.content] if pattern_type == PatternType.FAILURE else [],
            frequency=1,
            confidence=confidence,
            examples=[{"feedback_id": feedback.feedback_id, "content": feedback.content}]
        )

        self._pattern_cache[pattern_id] = pattern
        return pattern

    async def recognize_from_feedbacks(self, feedbacks: List[Feedback]) -> List[Pattern]:
        """从多个反馈中识别模式"""
        patterns = []

        # 按对象分组
        by_object: Dict[str, List[Feedback]] = defaultdict(list)
        for fb in feedbacks:
            by_object[f"{fb.object_type}:{fb.object_id}"].append(fb)

        # 对每组识别模式
        for key, group in by_object.items():
            # 统计情感
            sentiments = [fb.sentiment for fb in group]
            positive_count = sentiments.count(FeedbackSentiment.POSITIVE)
            negative_count = sentiments.count(FeedbackSentiment.NEGATIVE)

            # 计算平均分数
            avg_score = sum(fb.score for fb in group) / len(group) if group else 0.5

            pattern_id = f"pat_{uuid.uuid4().hex[:12]}"
            pattern_type = PatternType.SUCCESS if positive_count > negative_count else PatternType.FAILURE

            pattern = Pattern(
                pattern_id=pattern_id,
                pattern_type=pattern_type,
                description=f"{pattern_type.value} pattern for {key}",
                features=[
                    f"avg_score: {avg_score:.2f}",
                    f"positive: {positive_count}",
                    f"negative: {negative_count}"
                ],
                issues=[fb.content for fb in group if fb.sentiment == FeedbackSentiment.NEGATIVE],
                frequency=len(group),
                confidence=min(0.5 + len(group) * 0.05, 0.95),
                examples=[{"feedback_id": fb.feedback_id} for fb in group[:5]]
            )
            patterns.append(pattern)

        return patterns


class RuleOptimizer:
    """规则优化器

    根据模式优化规则：
    1. 成功模式 → 更新成功案例库
    2. 失败模式 → 生成确定性修复建议
    """

    def __init__(self):
        self._optimization_rules: Dict[str, Any] = {}

    async def optimize(self, pattern: Pattern) -> List[RuleUpdate]:
        """根据模式优化规则。"""
        updates = []

        if pattern.pattern_type == PatternType.SUCCESS:
            updates.extend(await self._create_success_case(pattern))
            if pattern.frequency >= 3:
                updates.extend(await self._suggest_threshold_increase(pattern))
        elif pattern.pattern_type == PatternType.FAILURE:
            updates.extend(await self._generate_fix_rules(pattern))

        return updates

    async def _create_failure_experience(self, pattern: Pattern, root_cause: str):
        """创建失败经验记录"""
        try:
            async with AsyncSessionLocal() as session:
                exp = FailureExperienceModel(
                    experience_id=f"fe_{uuid.uuid4().hex[:12]}",
                    case_type="pattern",
                    agent_type="auto",
                    title=f"Failure: {pattern.description[:100]}",
                    description=pattern.description,
                    error_type="pattern_failure",
                    error_message=pattern.description,
                    error_context={"pattern_id": pattern.pattern_id, "confidence": pattern.confidence},
                    root_cause=root_cause,
                    failure_pattern=pattern.pattern_type.value,
                    failure_features=pattern.features,
                    suggested_fix="; ".join(pattern.issues[:3]) if pattern.issues else None,
                    occurrence_count=pattern.frequency,
                    last_occurred_at=datetime.now(),
                    is_active=True,
                    is_resolved=False,
                )
                session.add(exp)
                await session.commit()
                logger.info(f"[RuleOptimizer] Created failure experience: {exp.experience_id}")
        except Exception as e:
            logger.warning(f"[RuleOptimizer] Failed to create failure experience: {e}")

    async def _create_success_case(self, pattern: Pattern) -> List[RuleUpdate]:
        """创建成功案例"""
        updates = []

        async with AsyncSessionLocal() as session:
            case = SuccessCaseModel(
                case_id=f"sc_{uuid.uuid4().hex[:12]}",
                case_type="pattern",
                agent_type="auto",
                title=f"Success: {pattern.description[:100]}",
                description=pattern.description,
                quality_score=pattern.confidence,
                quality_level="good" if pattern.confidence >= 0.8 else "acceptable",
                full_context={"pattern": {k: v for k, v in pattern.__dict__.items() if k != "_pattern_cache"}},
                usage_count=1,
                success_count=1,
                last_used_at=datetime.now(),
                is_active=True
            )
            session.add(case)
            await session.commit()

            updates.append(RuleUpdate(
                rule_id=f"case_{case.case_id}",
                update_type="add",
                new_value={"case_id": case.case_id},
                reason=f"Created success case from pattern {pattern.pattern_id}"
            ))

        return updates

    async def _generate_fix_rules(self, pattern: Pattern) -> List[RuleUpdate]:
        """生成修复规则"""
        updates = []

        # 分析问题，生成避免规则
        for issue in pattern.issues[:3]:  # 最多处理3个
            rule_id = f"avoid_{uuid.uuid4().hex[:8]}"

            update = RuleUpdate(
                rule_id=rule_id,
                update_type="add",
                new_value={
                    "rule_id": rule_id,
                    "name": f"避免: {issue[:50]}",
                    "description": f"根据失败模式 {pattern.pattern_id} 生成",
                    "condition": f"NOT contains(issue, '{issue[:30]}')",
                    "action": "reject",
                    "action_params": {"reason": issue}
                },
                reason=f"Generated avoid rule from pattern {pattern.pattern_id}"
            )
            updates.append(update)

        return updates

    async def _suggest_threshold_increase(self, pattern: Pattern) -> List[RuleUpdate]:
        """建议提高阈值"""
        return [RuleUpdate(
            rule_id="system_threshold",
            update_type="update",
            reason=f"Frequent success pattern: {pattern.pattern_id}"
        )]


class EvolutionMonitor:
    """进化监控

    监控进化过程的健康度
    """

    def __init__(self):
        self._baseline: Dict[str, float] = {}

    async def record_evolution(
        self,
        evolution_type: EvolutionType,
        description: str,
        before_state: Optional[Dict] = None,
        after_state: Optional[Dict] = None,
        trigger: str = "system",
        user_id: Optional[int] = None,
        project_id: Optional[int] = None
    ) -> str:
        """记录进化事件"""
        log_id = f"evo_{uuid.uuid4().hex[:12]}"

        async with AsyncSessionLocal() as session:
            log = EvolutionLog(
                log_id=log_id,
                evolution_type=evolution_type.value,
                trigger=trigger,
                description=description,
                before_state=before_state or {},
                after_state=after_state or {},
                user_id=user_id,
                project_id=project_id,
                status="completed",
                created_at=datetime.now(),
                completed_at=datetime.now()
            )
            session.add(log)
            await session.commit()

        return log_id

    async def get_health_report(self) -> Dict[str, Any]:
        """获取健康度报告"""
        async with AsyncSessionLocal() as session:
            # 统计近7天的进化事件
            cutoff = datetime.now() - timedelta(days=7)

            result = await session.execute(
                select(EvolutionLog)
                .where(EvolutionLog.created_at >= cutoff)
            )
            logs = result.scalars().all()

            # 按类型统计
            by_type: Dict[str, int] = defaultdict(int)
            for log in logs:
                by_type[log.evolution_type] += 1

            # 获取反馈统计
            fb_result = await session.execute(
                select(FeedbackModel)
                .where(FeedbackModel.created_at >= cutoff)
            )
            feedbacks = fb_result.scalars().all()

            positive = sum(1 for f in feedbacks if f.sentiment == "positive")
            negative = sum(1 for f in feedbacks if f.sentiment == "negative")
            total = len(feedbacks)

            success_rate = positive / total if total > 0 else 0.5

            return {
                "period": "7d",
                "evolution_events": len(logs),
                "evolution_by_type": dict(by_type),
                "feedbacks": {
                    "total": total,
                    "positive": positive,
                    "negative": negative,
                    "success_rate": round(success_rate * 100, 1)
                },
                "health_status": "healthy" if success_rate >= 0.6 else "needs_attention",
                "recommendations": self._generate_recommendations(success_rate, by_type)
            }

    def _generate_recommendations(
        self,
        success_rate: float,
        by_type: Dict[str, int]
    ) -> List[str]:
        """生成建议"""
        recommendations = []

        if success_rate < 0.5:
            recommendations.append("成功率较低，建议检查最近的变化")
        if by_type.get("rule_add", 0) > 10:
            recommendations.append("规则增加较快，建议合并相似规则")
        if by_type.get("memory_prune", 0) > 100:
            recommendations.append("记忆清理较多，建议检查整合策略")

        if not recommendations:
            recommendations.append("系统运行正常")

        return recommendations


# 全局实例
feedback_collector = FeedbackCollector()
pattern_recognizer = PatternRecognizer()
rule_optimizer = RuleOptimizer()
evolution_monitor = EvolutionMonitor()
