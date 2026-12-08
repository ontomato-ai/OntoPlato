"""质量 Gate 模块。

质量门禁是平台确定性能力；Skill 通过文件资产说明适用场景、
输出契约和评估准则，不再通过数据库 SkillConfig 热加载验证器。
"""

from .types import QualityGateType, QualityGateResult, QualityGateValidator
from .registry import register_quality_gate
from .service import validate_quality_gate

__all__ = [
    "QualityGateType",
    "QualityGateResult",
    "QualityGateValidator",
    "register_quality_gate",
    "validate_quality_gate",
]
