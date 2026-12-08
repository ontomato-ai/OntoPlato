"""Shared SQL target model and dialect helpers."""

from .identifiers import safe_identifier
from .model import SQLTargetModel, compile_sql_target_model

__all__ = ["SQLTargetModel", "compile_sql_target_model", "safe_identifier"]
