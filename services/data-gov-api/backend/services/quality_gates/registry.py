"""质量 Gate 注册表 - 完整实现。"""

from typing import Any, Dict, List, Optional

from app.log_config import get_logger
from services.quality_gates.types import QualityGateResult, QualityGateType, QualityGateValidator

logger = get_logger(__name__)

# 全局验证器注册表
_validators: Dict[QualityGateType, List[QualityGateValidator]] = {}


def register_quality_gate(
    gate_type: QualityGateType,
    name: str,
    description: str,
    validator_func: Any = None,
    config: Optional[Dict[str, Any]] = None,
    quality_threshold: float = 0.75,
) -> QualityGateValidator:
    """注册质量 Gate 验证器。"""
    validator = QualityGateValidator(
        gate_type=gate_type,
        name=name,
        description=description,
        validator_func=validator_func,
        config=config or {},
        quality_threshold=quality_threshold,
    )
    
    if gate_type not in _validators:
        _validators[gate_type] = []
    _validators[gate_type].append(validator)
    
    logger.info(f"Registered quality gate validator: {gate_type.value}.{name}")
    
    return validator


def _register_builtin_validators():
    """注册内置验证器。"""
    
    # SQL 语法验证器
    try:
        from services.quality_gates.sql_syntax_validator import validate_sql_syntax
        register_quality_gate(
            gate_type=QualityGateType.SQL_SYNTAX,
            name="sql_syntax_validator",
            description="SQL 语法校验（M3 MQL）",
            validator_func=validate_sql_syntax,
            config={},
            quality_threshold=1.0,
        )
    except ImportError as e:
        logger.warning(f"Failed to import SQL syntax validator: {e}")
    
    # 本体原则验证器
    try:
        from services.quality_gates.ontology_modeling_principles_validator import validate_ontology_modeling_principles
        register_quality_gate(
            gate_type=QualityGateType.ONTOLOGY_PRINCIPLES,
            name="ontology_modeling_principles_validator",
            description="本体 12 条原则校验",
            validator_func=validate_ontology_modeling_principles,
            config={
                "principles": [
                    {"id": 1, "name": "业务实体优先", "scored": False},
                    {"id": 2, "name": "奥卡姆剃刀", "scored": False},
                    {"id": 3, "name": "无双向关系"},
                    {"id": 4, "name": "关系语义优先"},
                    {"id": 5, "name": "强语义关系", "scored": False},
                    {"id": 6, "name": "属性归并", "scored": False},
                    {"id": 7, "name": "关系显性化", "scored": False},
                    {"id": 8, "name": "与上游一致", "scored": False},
                    {"id": 9, "name": "源字段处置（治理提示）", "scored": False},
                    {"id": 10, "name": "本体簇规模", "scored": False},
                    {"id": 11, "name": "对象技术键唯一"},
                    {"id": 12, "name": "状态与类型分离", "scored": False},
                ]
            },
            quality_threshold=0.9,
        )
    except ImportError as e:
        logger.warning(f"Failed to import ontology principles validator: {e}")


# 初始化时注册内置验证器
_register_builtin_validators()
