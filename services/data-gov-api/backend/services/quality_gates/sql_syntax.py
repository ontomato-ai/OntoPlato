"""Compatibility API for local M3 MQL structural validation."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Dict, List

from services.quality_gates.sql_syntax_validator import validate_m3_mql_structure


@dataclass
class SQLValidationResult:
    passed: bool
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    quality_score: float = 0.0


async def validate_m3_sql_strict(sql: str) -> SQLValidationResult:
    errors, warnings = validate_m3_mql_structure(sql)
    return SQLValidationResult(
        passed=not errors,
        errors=errors,
        warnings=warnings,
        quality_score=0.0 if errors else (0.9 if warnings else 1.0),
    )


def validate_m3_sql_quick(sql: str) -> Dict[str, Any]:
    result = asyncio.run(validate_m3_sql_strict(sql))
    return {
        "passed": result.passed,
        "errors": result.errors,
        "warnings": result.warnings,
        "quality_score": result.quality_score,
        "validation_mode": "local_structural_check",
        "target_validation_required": True,
    }
