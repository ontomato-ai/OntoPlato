"""对话摘要生成服务

功能：
1. 生成对话摘要
2. 异步更新 ConversationSession.current_summary
3. 支持增量更新和全量重建
"""
from __future__ import annotations

from typing import Optional, List, Dict, Any
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, update

from app.log_config import get_logger
from app.models import ConversationSession, ConversationMessage

logger = get_logger(__name__)


class ConversationSummaryService:
    """对话摘要生成服务"""
    
    def __init__(self, db: AsyncSession):
        self.db = db
        self.max_summary_tokens = 500  # 摘要最多 500 token
        self.summary_window = 20  # 最近 20 轮对话用于生成摘要
    
    async def generate_and_update_summary(
        self,
        conversation_id: str,
        force_rebuild: bool = False
    ) -> Optional[str]:
        """生成并更新对话摘要
        
        Args:
            conversation_id: 对话 ID（字符串）
            force_rebuild: 是否强制重建摘要（默认 False，增量更新）
            
        Returns:
            生成的摘要文本，失败返回 None
        """
        try:
            # 1. 查询 ConversationSession
            result = await self.db.execute(
                select(ConversationSession).where(
                    ConversationSession.conversation_id == conversation_id
                )
            )
            conversation = result.scalar_one_or_none()
            if not conversation:
                logger.warning(f"Conversation not found: {conversation_id}")
                return None
            
            # 2. 加载最近消息
            messages = await self._load_recent_messages(conversation.id)
            if not messages:
                logger.info(f"No messages to summarize for conversation {conversation_id}")
                return None
            
            # 3. 生成摘要
            summary = await self._generate_summary(messages, conversation.current_summary)
            if not summary:
                logger.warning(f"Failed to generate summary for conversation {conversation_id}")
                return None
            
            # 4. 更新数据库
            await self.db.execute(
                update(ConversationSession)
                .where(ConversationSession.conversation_id == conversation_id)
                .values(current_summary=summary, updated_at=datetime.now())
            )
            await self.db.commit()
            
            logger.info(f"Successfully updated summary for conversation {conversation_id}")
            return summary
            
        except Exception as e:
            logger.error(f"Failed to generate and update summary: {e}", exc_info=True)
            await self.db.rollback()
            return None
    
    async def _load_recent_messages(self, conversation_pk_id: int) -> List[Dict[str, Any]]:
        """加载最近消息"""
        result = await self.db.execute(
            select(ConversationMessage)
            .where(ConversationMessage.conversation_pk_id == conversation_pk_id)
            .order_by(ConversationMessage.created_at.desc())
            .limit(self.summary_window)
        )
        
        messages = []
        for msg in reversed(list(result.scalars().all())):  # 反转为时间正序
            messages.append({
                "role": msg.role,
                "content": msg.content or "",
                "created_at": msg.created_at.isoformat() if msg.created_at else None,
            })
        
        return messages
    
    async def _generate_summary(
        self,
        messages: List[Dict[str, Any]],
        current_summary: Optional[str] = None
    ) -> Optional[str]:
        """使用 LLM 生成对话摘要"""
        from utils.llm.manager import llm_manager, LLMRequest
        
        # 格式化消息
        formatted_messages = self._format_messages_for_summary(messages)
        
        # 构建 prompt
        if current_summary:
            # 增量更新
            prompt = f"""请更新以下对话摘要，整合最新的对话内容。

当前摘要：
{current_summary}

最新对话：
{formatted_messages}

请生成更新后的摘要，包括：
1. 用户的主要需求
2. 已完成的任务
3. 待办事项
4. 关键决策点
5. 重要事实（数据源、表名、字段等）

要求：简洁清晰，不超过 500 字。"""
        else:
            # 全量生成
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
            else:
                logger.warning(f"LLM summary generation failed: {result.error}")
                return self._simple_summary(messages)
                
        except Exception as e:
            logger.error(f"Failed to call LLM for summary: {e}")
            return self._simple_summary(messages)
    
    def _format_messages_for_summary(self, messages: List[Dict[str, Any]]) -> str:
        """格式化消息用于摘要"""
        parts = []
        for msg in messages[-self.summary_window:]:  # 最多取最近 N 轮
            role = "用户" if msg.get("role") == "user" else "AI"
            content = msg.get("content", "")[:200]  # 每条最多 200 字
            parts.append(f"{role}: {content}")
        
        return "\\n".join(parts)
    
    def _simple_summary(self, messages: List[Dict[str, Any]]) -> str:
        """简单摘要（降级方案）"""
        user_messages = [m for m in messages if m.get("role") == "user"]
        ai_messages = [m for m in messages if m.get("role") == "assistant"]
        
        return f"对话共 {len(messages)} 轮，其中用户提问 {len(user_messages)} 次，AI 回复 {len(ai_messages)} 次。"


# 全局工厂函数
def get_conversation_summary_service(db: AsyncSession) -> ConversationSummaryService:
    """获取对话摘要服务实例"""
    return ConversationSummaryService(db)
