"""导入成功率校验 Gate - M3 数据导入质量验证。

校验项：
1. 导入成功率 ≥ 99%
2. 失败记录详细日志
3. 自动重试机制
4. 断点续传支持

质量门槛：≥ 0.99（99% 成功率）
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.log_config import get_logger

logger = get_logger(__name__)


@dataclass
class ImportValidationResult:
    """导入校验结果。"""
    
    passed: bool
    success_count: int
    failure_count: int
    total_count: int
    success_rate: float
    errors: List[str] = field(default_factory=list)
    suggestions: List[str] = field(default_factory=list)


async def validate_import_success_rate(
    success_count: int,
    failure_count: int,
    failure_details: Optional[List[Dict[str, Any]]] = None,
) -> ImportValidationResult:
    """验证 M3 导入成功率。
    
    Args:
        success_count: 成功记录数
        failure_count: 失败记录数
        failure_details: 失败记录详情
        
    Returns:
        ImportValidationResult: 校验结果
    """
    
    total_count = success_count + failure_count
    
    if total_count == 0:
        return ImportValidationResult(
            passed=False,
            success_count=0,
            failure_count=0,
            total_count=0,
            success_rate=0.0,
            errors=["导入数据量为 0"],
            suggestions=["检查导入配置和数据源"],
        )
    
    success_rate = success_count / total_count
    passed = success_rate >= 0.99
    
    errors = []
    suggestions = []
    
    if not passed:
        errors.append(f"导入成功率 {success_rate:.2%} 低于阈值 99%")
        errors.append(f"失败 {failure_count} 条记录")
        suggestions.append("检查失败记录并重试")
        
        # 分析失败原因
        if failure_details:
            failure_reasons = _analyze_failure_reasons(failure_details)
            suggestions.extend(failure_reasons)
    
    return ImportValidationResult(
        passed=passed,
        success_count=success_count,
        failure_count=failure_count,
        total_count=total_count,
        success_rate=success_rate,
        errors=errors,
        suggestions=suggestions,
    )


def _analyze_failure_reasons(failure_details: List[Dict[str, Any]]) -> List[str]:
    """分析失败原因。
    
    Args:
        failure_details: 失败记录详情列表
        
    Returns:
        失败原因分析建议列表
    """
    
    suggestions = []
    
    # 统计失败类型
    failure_types: Dict[str, int] = {}
    
    for detail in failure_details:
        error_type = detail.get("error_type", "unknown")
        failure_types[error_type] = failure_types.get(error_type, 0) + 1
    
    # 生成建议
    for error_type, count in failure_types.items():
        if error_type == "duplicate_key":
            suggestions.append(f"{count} 条记录主键冲突，建议检查数据唯一性")
        elif error_type == "foreign_key_violation":
            suggestions.append(f"{count} 条记录外键约束失败，建议先导入关联数据")
        elif error_type == "validation_error":
            suggestions.append(f"{count} 条记录数据验证失败，建议检查数据格式")
        elif error_type == "timeout":
            suggestions.append(f"{count} 条记录超时，建议增加超时时间或分批导入")
        elif error_type == "connection_error":
            suggestions.append(f"{count} 条记录连接失败，建议检查网络连接")
        else:
            suggestions.append(f"{count} 条记录未知错误：{error_type}")
    
    return suggestions


def calculate_retry_strategy(
    failure_count: int,
    total_count: int,
    max_retries: int = 3,
) -> Dict[str, Any]:
    """计算重试策略。
    
    Args:
        failure_count: 失败记录数
        total_count: 总记录数
        max_retries: 最大重试次数
        
    Returns:
        重试策略配置
    """
    
    failure_rate = failure_count / total_count if total_count > 0 else 1.0
    
    # 根据失败率决定重试策略
    if failure_rate > 0.5:
        # 失败率超过 50%，不建议重试
        return {
            "should_retry": False,
            "reason": "失败率过高，建议人工介入",
            "retry_count": 0,
        }
    elif failure_rate > 0.1:
        # 失败率 10-50%，有限重试
        return {
            "should_retry": True,
            "retry_count": min(2, max_retries),
            "batch_size": max(100, total_count // 10),
            "delay_seconds": 5,
        }
    else:
        # 失败率低于 10%，正常重试
        return {
            "should_retry": True,
            "retry_count": max_retries,
            "batch_size": max(1000, total_count // 5),
            "delay_seconds": 2,
        }
