"""Quality Gate service API.

This module provides the package-level compatibility entrypoint used by older
runtime code while executing validators registered in the current
``services.quality_gates`` package.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from app.log_config import get_logger
from services.quality_gates.registry import _validators
from services.quality_gates.types import QualityGateResult, QualityGateType

logger = get_logger(__name__)


async def validate_quality_gate(
    gate_type: QualityGateType,
    output: Dict[str, Any],
    context: Any = None,
    validator_name: Optional[str] = None,
    **kwargs: Any,
) -> QualityGateResult:
    """Validate a quality gate and return a structured result.

    The current package uses registered validators and returns a stable
    structured result for Harness runtime callers.
    """
    if not isinstance(gate_type, QualityGateType):
        gate_type = QualityGateType(str(gate_type))

    validators = list(_validators.get(gate_type, []))
    if validator_name:
        validators = [item for item in validators if item.name == validator_name]

    if validators:
        return await _run_registered_validators(gate_type, validators, output, context=context, **kwargs)

    return await _validate_builtin(gate_type, output, context=context)


async def _run_registered_validators(
    gate_type: QualityGateType,
    validators: list,
    output: Dict[str, Any],
    *,
    context: Any = None,
    **kwargs: Any,
) -> QualityGateResult:
    results = []
    issues = []
    suggestions = []

    for validator in validators:
        if validator.validator_func is None:
            results.append(
                QualityGateResult(
                    gate_type=gate_type,
                    passed=True,
                    quality_score=1.0,
                    metadata={"validator": validator.name, "note": "validator_func_not_configured"},
                )
            )
            continue
        try:
            result = await validator.validator_func(output, validator.config)
            if isinstance(result, QualityGateResult):
                results.append(result)
            elif isinstance(result, dict):
                results.append(_result_from_dict(gate_type, result, validator.name))
            else:
                results.append(
                    QualityGateResult(
                        gate_type=gate_type,
                        passed=False,
                        quality_score=0.0,
                        issues=[f"验证器 {validator.name} 返回了不支持的结果类型"],
                        metadata={"validator": validator.name, "result_type": type(result).__name__},
                    )
                )
        except Exception as exc:
            logger.warning("Quality gate validator %s failed: %s", validator.name, exc)
            results.append(
                QualityGateResult(
                    gate_type=gate_type,
                    passed=False,
                    quality_score=0.0,
                    issues=[str(exc)],
                    suggestions=["请检查质量门禁验证器配置和输入数据。"],
                    metadata={"validator": validator.name, "error": str(exc)},
                )
            )

    for result in results:
        issues.extend(result.issues or [])
        suggestions.extend(result.suggestions or [])

    if not results:
        return await _validate_builtin(gate_type, output, context=context)

    quality_score = sum(float(result.quality_score or 0.0) for result in results) / len(results)
    return QualityGateResult(
        gate_type=gate_type,
        passed=all(result.passed for result in results),
        quality_score=round(quality_score, 4),
        issues=issues,
        suggestions=suggestions,
        metadata={
            "validators": [getattr(validator, "name", "") for validator in validators],
            "results": [result.to_dict() for result in results],
        },
    )


def _result_from_dict(gate_type: QualityGateType, result: Dict[str, Any], validator_name: str) -> QualityGateResult:
    return QualityGateResult(
        gate_type=gate_type,
        passed=bool(result.get("passed", result.get("success", False))),
        quality_score=float(result.get("quality_score", result.get("score", 0.0)) or 0.0),
        issues=list(result.get("issues") or result.get("errors") or []),
        suggestions=list(result.get("suggestions") or []),
        metadata={
            "validator": validator_name,
            **(result.get("metadata") or {}),
        },
    )


async def _validate_builtin(
    gate_type: QualityGateType,
    output: Dict[str, Any],
    *,
    context: Any = None,
) -> QualityGateResult:
    if gate_type == QualityGateType.IMPORT_SUCCESS_RATE:
        return _validate_import_success_rate(output)
    return _validate_data_quality(gate_type, output)


def _validate_import_success_rate(output: Dict[str, Any]) -> QualityGateResult:
    status = str(output.get("status") or "").lower()
    errors = output.get("errors") or []
    imported = output.get("imported_count", output.get("imported", 0)) or 0
    total = output.get("total_count", output.get("total", 0)) or 0

    if status == "failed" or errors:
        return QualityGateResult(
            gate_type=QualityGateType.IMPORT_SUCCESS_RATE,
            passed=False,
            quality_score=0.0,
            issues=[f"导入失败: {errors[0] if errors else status}"],
            suggestions=["检查导入错误并重试。"],
            metadata={"gate_type": "import_success_rate"},
        )

    if total:
        success_rate = float(imported) / float(total)
        return QualityGateResult(
            gate_type=QualityGateType.IMPORT_SUCCESS_RATE,
            passed=success_rate >= 0.9,
            quality_score=max(0.0, min(1.0, success_rate)),
            issues=[] if success_rate >= 0.9 else [f"导入成功率过低: {success_rate:.1%}"],
            suggestions=[] if success_rate >= 0.9 else ["检查失败数据项并修正。"],
            metadata={"gate_type": "import_success_rate", "imported": imported, "total": total},
        )

    success = bool(output.get("success")) or status in {"success", "completed", "started"}
    return QualityGateResult(
        gate_type=QualityGateType.IMPORT_SUCCESS_RATE,
        passed=success,
        quality_score=1.0 if success else 0.5,
        issues=[] if success else ["导入状态未知"],
        suggestions=[] if success else ["检查导入工作流是否正常完成。"],
        metadata={"gate_type": "import_success_rate", "status": status},
    )


def _validate_data_quality(gate_type: QualityGateType, output: Dict[str, Any]) -> QualityGateResult:
    issues = []
    suggestions = []
    score = 1.0

    if not output:
        return QualityGateResult(
            gate_type=gate_type,
            passed=False,
            quality_score=0.0,
            issues=["输出为空"],
            suggestions=["确保执行产生了有效输出。"],
            metadata={"gate_type": gate_type.value},
        )

    if output.get("error"):
        issues.append(f"输出包含错误: {output['error']}")
        suggestions.append("检查并修复错误后重试。")
        score -= 0.5
    if str(output.get("status") or "").lower() == "failed":
        issues.append("执行状态为失败")
        suggestions.append("查看日志了解失败原因。")
        score -= 0.5

    has_content = any(output.get(key) is not None for key in ("result", "data", "output", "content", "results"))
    if not has_content and str(output.get("status") or "").lower() != "started":
        issues.append("输出缺少有效的 result/data/output 字段")
        suggestions.append("确保输出包含有效的数据字段。")
        score -= 0.2

    score = max(0.0, min(1.0, score))
    return QualityGateResult(
        gate_type=gate_type,
        passed=score >= 0.5,
        quality_score=score,
        issues=issues,
        suggestions=suggestions,
        metadata={
            "gate_type": gate_type.value,
            "output_size": len(str(output)),
            "has_error": bool(output.get("error")),
        },
    )
