"""关键帧提取器（B 端版 - 用于审计）

关键帧类型：
- decision: 决策点（"决定"、"确定"、"选择"）
- review: 复核点（"复核"、"检查"、"确认"）
- fact: 关键事实（数据源、表名、字段、ID）
- task: 任务节点（"任务"、"待办"、"下一步"）
- risk: 风险点（"错误"、"警告"、"失败"）
- artifact: 产物点（"生成"、"创建"、"导出"）
"""
from __future__ import annotations

from typing import Dict, List, Any
from dataclasses import dataclass, field
from datetime import datetime

from app.log_config import get_logger

logger = get_logger(__name__)


@dataclass
class KeyFrame:
    """关键帧"""
    type: str  # decision/review/fact/task
    content: str
    timestamp: Optional[str] = None
    message_id: Optional[str] = None
    confidence: float = 0.8  # 置信度


class KeyFrameExtractor:
    """关键帧提取器"""
    
    # 关键帧关键词（可扩展）
    KEY_FRAME_KEYWORDS = {
        "decision": [
            "决定", "确定", "选择", "确认", "采用", "放弃",
            "decide", "confirm", "choose", "adopt",
        ],
        "review": [
            "复核", "检查", "校验", "确认", "review", "verify", "check",
        ],
        "fact": [
            "数据源", "表名", "字段", "ID", "主键", "外键",
            "datasource", "table", "column", "field", "primary key",
        ],
        "task": [
            "任务", "待办", "下一步", "计划", "安排",
            "task", "todo", "next step", "plan",
        ],
        "risk": [
            "错误", "警告", "失败", "异常", "问题", "风险",
            "error", "warning", "failed", "exception", "issue", "risk",
        ],
        "artifact": [
            "生成", "创建", "导出", "保存", "发布", "产物",
            "generate", "create", "export", "save", "publish", "artifact",
        ],
    }
    
    # 高置信度模式（精确匹配）
    HIGH_CONFIDENCE_PATTERNS = {
        "decision": ["决定采用", "确定使用", "确认执行"],
        "review": ["完成复核", "确认执行", "校验通过"],
        "fact": ["数据源名称", "表结构", "主键 ID"],
        "task": ["任务已创建", "待办事项", "下一步计划"],
        "risk": ["错误发生", "警告提示", "执行失败"],
        "artifact": ["已生成", "已创建", "已导出"],
    }
    
    async def extract(self, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """提取关键帧"""
        key_frames = []
        
        for msg in messages:
            content = msg.get("content", "")
            if not content:
                continue
            
            # 检测关键帧类型
            for frame_type, keywords in self.KEY_FRAME_KEYWORDS.items():
                if self._contains_keywords(content, keywords):
                    confidence = self._calculate_confidence(content, frame_type)
                    
                    key_frames.append({
                        "type": frame_type,
                        "content": self._extract_relevant_content(content, frame_type),
                        "timestamp": msg.get("created_at"),
                        "message_id": msg.get("id"),
                        "confidence": confidence,
                    })
        
        # 按置信度排序，返回 Top 20
        key_frames.sort(key=lambda x: x["confidence"], reverse=True)
        return key_frames[:20]
    
    def _contains_keywords(self, text: str, keywords: List[str]) -> bool:
        """检查文本是否包含关键词"""
        text_lower = text.lower()
        return any(kw.lower() in text_lower for kw in keywords)
    
    def _calculate_confidence(self, text: str, frame_type: str) -> float:
        """计算置信度"""
        base_confidence = 0.6
        
        # 检查高置信度模式
        high_conf_patterns = self.HIGH_CONFIDENCE_PATTERNS.get(frame_type, [])
        for pattern in high_conf_patterns:
            if pattern in text:
                return 0.95
        
        # 关键词密度
        keywords = self.KEY_FRAME_KEYWORDS.get(frame_type, [])
        match_count = sum(1 for kw in keywords if kw.lower() in text.lower())
        
        if match_count >= 3:
            return min(0.8 + (match_count - 3) * 0.05, 0.95)
        elif match_count >= 1:
            return base_confidence + match_count * 0.1
        
        return base_confidence
    
    def _extract_relevant_content(self, text: str, frame_type: str) -> str:
        """提取相关内容（前后各 50 字）"""
        keywords = self.KEY_FRAME_KEYWORDS.get(frame_type, [])
        
        # 找到第一个匹配的关键词
        match_pos = -1
        for kw in keywords:
            pos = text.lower().find(kw.lower())
            if pos != -1:
                match_pos = pos
                break
        
        if match_pos == -1:
            return text[:200]
        
        # 提取前后文
        start = max(0, match_pos - 50)
        end = min(len(text), match_pos + 150)
        
        excerpt = text[start:end]
        
        # 添加省略号
        if start > 0:
            excerpt = "..." + excerpt
        if end < len(text):
            excerpt = excerpt + "..."
        
        return excerpt


# 全局实例
key_frame_extractor = KeyFrameExtractor()
