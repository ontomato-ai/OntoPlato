# -*- coding: utf-8 -*-
"""数据源「行范围」（按条件排除行）接口的数据模型。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class RowScopeCondition(BaseModel):
    """单条排除条件：`{column, op, value}`（op 与 source_row_filter 同词汇）。"""

    column: str = Field(..., min_length=1, max_length=200)
    op: str = Field(..., min_length=1, max_length=32)
    value: Any = None


class RowScopeSaveRequest(BaseModel):
    enabled: bool = True
    match_mode: Literal["any", "all"] = "any"
    exclusions: list[RowScopeCondition] = Field(default_factory=list)


class RowScopePreviewRequest(BaseModel):
    table_name: str = Field(..., min_length=1, max_length=200)
    match_mode: Literal["any", "all"] = "any"
    exclusions: list[RowScopeCondition] = Field(default_factory=list)
