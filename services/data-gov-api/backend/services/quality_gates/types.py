"""质量 Gate 类型定义。"""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional, Callable, Awaitable

from pydantic import BaseModel, Field


class QualityGateType(str, Enum):
    """质量 Gate 类型。
    
    这些是预定义的 Gate 类型，但具体验证规则由 AI/配置决定。
    """
    
    SQL_SYNTAX = "sql_syntax"  # SQL 语法校验
    ONTOLOGY_PRINCIPLES = "ontology_principles"  # 本体原则校验（不硬编码 12 条）
    IMPORT_SUCCESS_RATE = "import_success_rate"  # 导入成功率
    DATA_QUALITY = "data_quality"  # 数据质量校验
    SCHEMA_CONSISTENCY = "schema_consistency"  # Schema 一致性
    HUMAN_CONFIRMATION = "human_confirmation"  # 人工确认


class QualityGateResult(BaseModel):
    """质量 Gate 验证结果。"""
    
    gate_type: QualityGateType = Field(..., description="Gate 类型")
    passed: bool = Field(..., description="是否通过")
    quality_score: float = Field(..., ge=0.0, le=1.0, description="质量评分")
    issues: List[str] = Field(default_factory=list, description="问题列表")
    suggestions: List[str] = Field(default_factory=list, description="建议列表")
    metadata: Dict[str, Any] = Field(default_factory=dict, description="元数据")
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典格式。"""
        return {
            "gate_type": self.gate_type.value,
            "passed": self.passed,
            "quality_score": self.quality_score,
            "issues": self.issues,
            "suggestions": self.suggestions,
            "metadata": self.metadata,
        }


class QualityGateValidator(BaseModel):
    """质量 Gate 验证器定义。
    
    允许动态注册验证器，而不是硬编码。
    """
    
    gate_type: QualityGateType
    name: str
    description: str
    validator_func: Optional[Any] = None  # 验证函数（Callable）
    config: Dict[str, Any] = Field(default_factory=dict)  # 验证配置
    quality_threshold: float = Field(default=0.75, ge=0.0, le=1.0)  # 质量阈值
    
    class Config:
        arbitrary_types_allowed = True
