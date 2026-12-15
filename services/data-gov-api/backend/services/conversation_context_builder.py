"""对话上下文构建器（B 端版 - 动态压缩）

核心原则：
1. 从数据库加载完整对话（永久存储）
2. 根据模型 token 限制动态压缩（仅本次请求使用）
3. 压缩结果不存储，下次请求重新构建
"""
from __future__ import annotations

from typing import Dict, List, Optional, Any, Tuple
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.log_config import get_logger
from app.models import ConversationMessage, ConversationAttachment, ConversationContextItem
from services.key_frame_extractor import KeyFrameExtractor

logger = get_logger(__name__)


@dataclass
class CompressedConversation:
    """压缩后的对话"""
    recent_messages: List[Dict[str, Any]]  # 最近 N 轮完整对话
    summary: Optional[str]  # 旧对话摘要（仅本次请求使用）
    key_frames: List[Dict[str, Any]]  # 关键帧（仅本次请求使用）
    is_compressed: bool = False
    original_message_count: int = 0
    compressed_message_count: int = 0


@dataclass
class LLMRequestContext:
    """LLM 请求上下文"""
    system: str  # 系统提示词
    knowledge: Dict[str, Any]  # 知识库（Rules, Skills, Tools）
    conversation: CompressedConversation  # 压缩后的对话
    current: Dict[str, Any]  # 当前上下文（附件、页面上下文等）
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_messages(self) -> List[Dict[str, str]]:
        """转换为 LLM 消息格式"""
        messages = []
        
        # 1. System message
        if self.system:
            messages.append({"role": "system", "content": self.system})
        
        # 2. Knowledge context（作为 system 的一部分或单独消息）
        if self.knowledge:
            knowledge_text = self._format_knowledge(self.knowledge)
            if knowledge_text:
                messages.append({"role": "system", "content": f"[知识库]\n{knowledge_text}"})
        
        # 3. Conversation history
        if self.conversation.is_compressed:
            # 有压缩：添加摘要 + 关键帧 + 最近对话
            if self.conversation.summary:
                messages.append({
                    "role": "system",
                    "content": f"[历史对话摘要]\n{self.conversation.summary}"
                })
            
            if self.conversation.key_frames:
                key_frames_text = self._format_key_frames(self.conversation.key_frames)
                messages.append({
                    "role": "system",
                    "content": f"[关键帧]\n{key_frames_text}"
                })
        
        # 最近对话
        for msg in self.conversation.recent_messages:
            messages.append({
                "role": msg.get("role", "user"),
                "content": msg.get("content", "")
            })
        
        # 4. Current context
        if self.current:
            current_text = self._format_current_context(self.current)
            if current_text:
                messages.append({"role": "user", "content": f"[当前上下文]\n{current_text}"})
        
        return messages
    
    def _format_knowledge(self, knowledge: Dict[str, Any]) -> str:
        """格式化知识库"""
        parts = []
        
        if knowledge.get("rules"):
            parts.append(f"规则：{len(knowledge['rules'])} 条")
        
        if knowledge.get("skills"):
            parts.append(f"技能：{len(knowledge['skills'])} 个")
        
        if knowledge.get("tools"):
            parts.append(f"工具：{len(knowledge['tools'])} 个")
        
        return "\n".join(parts) if parts else ""
    
    def _format_key_frames(self, key_frames: List[Dict[str, Any]]) -> str:
        """格式化关键帧"""
        parts = []
        for frame in key_frames[:10]:  # 最多 10 个
            parts.append(f"- [{frame.get('type', 'info')}] {frame.get('content', '')[:200]}")
        
        return "\n".join(parts)
    
    def _format_current_context(self, current: Dict[str, Any]) -> str:
        """格式化当前上下文"""
        parts = []
        
        if current.get("attachments"):
            parts.append(f"附件：{len(current['attachments'])} 个")
        
        if current.get("page_context"):
            parts.append(f"页面：{current['page_context'].get('module', 'unknown')}")
        
        if current.get("execution_status"):
            parts.append(f"执行状态：{current['execution_status']}")
        
        return "\n".join(parts) if parts else ""


class ConversationContextBuilder:
    """对话上下文构建器"""
    
    def __init__(self, db: AsyncSession):
        self.db = db
        self.key_frame_extractor = KeyFrameExtractor()
        
        # 压缩配置
        self.window_size = 10  # 保留最近 10 轮完整对话
        self.summary_threshold = 50  # 超过 50 轮开始压缩
        self.max_summary_tokens = 500  # 摘要最多 500 token
    
    async def build(
        self,
        conversation_id: str,
        model_context_window: int = 128000,  # 默认 128K（Qwen-Max）
        reserved_ratio: float = 0.2,  # 预留 20% 给响应
        include_task_snapshot: bool = True,  # 是否包含任务状态快照
    ) -> LLMRequestContext:
        """构建 LLM 请求上下文"""
        
        # 0. 根据 conversation_id 查询 ConversationSession，获取 pk_id
        from app.models import ConversationSession
        result = await self.db.execute(
            select(ConversationSession).where(ConversationSession.conversation_id == conversation_id)
        )
        conversation = result.scalar_one_or_none()
        if not conversation:
            raise ValueError(f"Conversation not found: {conversation_id}")
        
        conversation_pk_id = conversation.id
        
        # 1. 从数据库加载完整对话
        all_messages = await self._load_all_messages(conversation_pk_id)
        
        # 2. 计算可用 token 预算
        available_tokens = int(model_context_window * (1 - reserved_ratio))
        
        # 3. 构建系统层（固定）
        system_layer = await self._build_system_layer()
        
        # 4. 构建知识层（动态）
        knowledge_layer = await self._build_knowledge_layer(conversation_pk_id)
        
        # 5. 计算固定层 token
        fixed_tokens = self._count_tokens(system_layer) + self._estimate_knowledge_tokens(knowledge_layer)
        remaining_tokens = available_tokens - fixed_tokens
        
        # 6. 动态压缩对话层
        conversation_layer = await self._compress_conversation(
            all_messages,
            remaining_tokens
        )
        
        # 7. 构建当前上下文层
        current_layer = await self._build_current_layer(conversation_pk_id)
        
        # 8. 注入任务状态快照（如果需要）
        if include_task_snapshot:
            task_snapshot = await self._extract_task_state_snapshot(conversation_id)
            if task_snapshot:
                current_layer["task_state_snapshot"] = task_snapshot
        
        return LLMRequestContext(
            system=system_layer,
            knowledge=knowledge_layer,
            conversation=conversation_layer,
            current=current_layer,
            metadata={
                "original_message_count": len(all_messages),
                "compressed_message_count": len(conversation_layer.recent_messages),
                "is_compressed": conversation_layer.is_compressed,
                "estimated_tokens": fixed_tokens + self._estimate_conversation_tokens(conversation_layer),
                "model_context_window": model_context_window,
                "available_tokens": available_tokens,
            }
        )
    
    async def _load_all_messages(self, conversation_pk_id: int) -> List[Dict[str, Any]]:
        """从数据库加载完整对话"""
        result = await self.db.execute(
            select(ConversationMessage)
            .where(ConversationMessage.conversation_pk_id == conversation_pk_id)
            .order_by(ConversationMessage.created_at.asc())
        )
        
        messages = []
        for msg in result.scalars().all():
            messages.append({
                "id": msg.message_id,
                "role": msg.role,
                "content": msg.content or "",
                "created_at": msg.created_at.isoformat() if msg.created_at else None,
                "token_estimate": msg.token_estimate,
            })
        
        return messages
    
    async def _build_system_layer(self) -> str:
        """构建系统层（由 PromptConfig 元数据指向 Skill prompt 资产）。"""
        from services.prompt_resolver import PromptResolver

        resolution = await PromptResolver(self.db).resolve(
            prompt_key="system.global_ai_workbench",
            variables={},
            fallback=None,
        )
        return "\n\n".join(
            part for part in [resolution.system_prompt, resolution.user_prompt] if part
        )
    
    async def _build_knowledge_layer(self, conversation_pk_id: int) -> Dict[str, Any]:
        """构建知识层（Rules, Skills, Tools）"""
        # TODO: 从数据库加载当前会话相关的 Rules, Skills, Tools
        # 暂时返回空
        return {
            "rules": [],
            "skills": [],
            "tools": [],
        }
    
    async def _compress_conversation(
        self,
        all_messages: List[Dict[str, Any]],
        max_tokens: int,
    ) -> CompressedConversation:
        """压缩对话历史"""
        
        # 判断是否需要压缩
        if len(all_messages) <= self.summary_threshold:
            # 不需要压缩
            return CompressedConversation(
                recent_messages=all_messages,
                summary=None,
                key_frames=[],
                is_compressed=False,
                original_message_count=len(all_messages),
                compressed_message_count=len(all_messages),
            )
        
        # 需要压缩：滑动窗口 + 摘要 + 关键帧
        
        # 1. 保留最近 N 轮完整对话
        recent_messages = all_messages[-self.window_size:]
        
        # 2. 压缩旧对话为摘要
        old_messages = all_messages[:-self.window_size]
        summary = None
        
        if old_messages:
            summary = await self._generate_summary(old_messages)
        
        # 3. 提取关键帧
        key_frames = await self.key_frame_extractor.extract(old_messages)
        
        return CompressedConversation(
            recent_messages=recent_messages,
            summary=summary,
            key_frames=key_frames,
            is_compressed=True,
            original_message_count=len(all_messages),
            compressed_message_count=len(recent_messages),
        )
    
    async def _generate_summary(self, messages: List[Dict[str, Any]]) -> str:
        """使用 LLM 生成对话摘要"""
        from utils.llm.manager import llm_manager, LLMRequest
        
        # 格式化旧对话
        formatted_messages = self._format_messages_for_summary(messages)
        
        prompt = f"""请总结以下对话的核心内容，包括：
1. 用户的主要需求
2. 已完成的任务
3. 待办事项
4. 关键决策点
5. 重要事实（数据源、表名、字段等）

对话历史：
{formatted_messages}

请用简洁的语言总结（不超过 500 字）："""
        
        try:
            result = await llm_manager.chat(LLMRequest(
                prompt=prompt,
                max_tokens=self.max_summary_tokens,
                temperature=0.3,
            ))
            
            if result.success:
                return result.content
        except Exception as e:
            logger.error(f"Failed to generate conversation summary: {e}")
        
        # 降级方案：简单拼接
        return self._simple_summary(messages)
    
    def _format_messages_for_summary(self, messages: List[Dict[str, Any]]) -> str:
        """格式化消息用于摘要"""
        parts = []
        for msg in messages[-30:]:  # 最多取最近 30 轮
            role = "用户" if msg.get("role") == "user" else "AI"
            content = msg.get("content", "")[:200]  # 每条最多 200 字
            parts.append(f"{role}: {content}")
        
        return "\n".join(parts)
    
    def _simple_summary(self, messages: List[Dict[str, Any]]) -> str:
        """简单摘要（降级方案）"""
        user_messages = [m for m in messages if m.get("role") == "user"]
        ai_messages = [m for m in messages if m.get("role") == "assistant"]
        
        return f"历史对话共 {len(messages)} 轮，其中用户提问 {len(user_messages)} 次，AI 回复 {len(ai_messages)} 次。"
    
    async def _build_current_layer(self, conversation_pk_id: int) -> Dict[str, Any]:
        """构建当前上下文层"""
        current = {}
        
        # 加载附件
        attachments_result = await self.db.execute(
            select(ConversationAttachment)
            .where(ConversationAttachment.conversation_pk_id == conversation_pk_id)
            .order_by(ConversationAttachment.created_at.desc())
            .limit(5)
        )
        attachments = attachments_result.scalars().all()
        
        if attachments:
            current["attachments"] = [
                {
                    "file_name": att.file_name,
                    "file_type": att.file_type,
                    "summary": att.summary,
                }
                for att in attachments
            ]
        
        # 加载页面上下文
        context_items_result = await self.db.execute(
            select(ConversationContextItem)
            .where(ConversationContextItem.conversation_pk_id == conversation_pk_id)
            .where(ConversationContextItem.item_type == "page_context")
            .where(ConversationContextItem.is_active == True)
            .order_by(ConversationContextItem.created_at.desc())
            .limit(1)
        )
        context_item = context_items_result.scalar_one_or_none()
        
        if context_item and context_item.normalized_content:
            current["page_context"] = context_item.normalized_content
        
        return current
    
    def _count_tokens(self, text: str) -> int:
        """估算 token 数（中文字符 * 1.5）"""
        if not text:
            return 0
        
        # 简单估算：中文 ~1.5 token/字，英文 ~0.25 token/字符
        chinese_chars = sum(1 for c in text if '\u4e00' <= c <= '\u9fff')
        other_chars = len(text) - chinese_chars
        
        return int(chinese_chars * 1.5 + other_chars * 0.25)
    
    def _estimate_knowledge_tokens(self, knowledge: Dict[str, Any]) -> int:
        """估算知识层 token"""
        # 粗略估算
        return 500  # 默认预留 500 token
    
    def _estimate_conversation_tokens(self, conversation: CompressedConversation) -> int:
        """估算对话层 token"""
        total = 0
        
        # 摘要
        if conversation.summary:
            total += self._count_tokens(conversation.summary)
        
        # 关键帧
        for frame in conversation.key_frames:
            total += self._count_tokens(frame.get("content", ""))
        
        # 最近对话
        for msg in conversation.recent_messages:
            total += self._count_tokens(msg.get("content", ""))
        
        return total
    
    async def _extract_task_state_snapshot(self, conversation_id: str) -> Optional[Dict[str, Any]]:
        """从 ExecutionContextSnapshot 提取任务状态快照"""
        from app.models.ai_runtime import ExecutionContextSnapshot
        
        try:
            # 查询最近的执行上下文快照
            result = await self.db.execute(
                select(ExecutionContextSnapshot)
                .where(ExecutionContextSnapshot.conversation_id == conversation_id)
                .order_by(ExecutionContextSnapshot.created_at.desc())
                .limit(1)
            )
            latest_execution = result.scalar_one_or_none()
            
            if not latest_execution:
                return None
            
            # 提取任务关键信息
            context_summary = latest_execution.context_summary or {}
            skill_pack = latest_execution.skill_pack or {}
            policy_pack = latest_execution.policy_pack or {}
            skill_keys = skill_pack.get("skill_keys") or skill_pack.get("selected_skill_keys") or []
            candidate_skills = skill_pack.get("guidance_candidates") or []
            primary_skill = (
                skill_keys[0]
                if skill_keys
                else (candidate_skills[0].get("skill_key") if candidate_skills and isinstance(candidate_skills[0], dict) else None)
            )
            
            # 构建任务状态快照
            snapshot = {
                "task_id": latest_execution.execution_context_id,
                "task_type": primary_skill or context_summary.get("target_module"),
                "status": latest_execution.execution_status,
                "current_stage": skill_pack.get("stage") or context_summary.get("target_stage"),
                "progress": self._estimate_progress(latest_execution.execution_status),
                "related_entities": {
                    "conversation_id": conversation_id,
                    "runtime_id": latest_execution.runtime_id,
                    "runtime_type": latest_execution.runtime_type,
                    "target_module": context_summary.get("target_module"),
                    "project_id": context_summary.get("project_id"),
                },
                "runtime_id": latest_execution.runtime_id,
                "runtime_type": latest_execution.runtime_type,
                "execution_status": latest_execution.execution_status,
            }
            
            return snapshot
            
        except Exception as e:
            logger.warning(f"Failed to extract task state snapshot: {e}")
            return None
    
    def _estimate_progress(self, execution_status: str) -> float:
        """根据执行状态估算进度"""
        status_progress_map = {
            "draft": 0.0,
            "pending": 0.1,
            "running": 0.5,
            "completed": 1.0,
            "success": 1.0,
            "failed": 0.0,
            "cancelled": 0.0,
        }
        return status_progress_map.get(execution_status, 0.0)
    
# 全局工厂函数
def get_conversation_context_builder(db: AsyncSession) -> ConversationContextBuilder:
    """获取上下文构建器实例"""
    return ConversationContextBuilder(db)

