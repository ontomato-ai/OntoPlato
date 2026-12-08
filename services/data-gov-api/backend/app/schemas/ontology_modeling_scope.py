"""API contracts for project-level ontology modeling scope."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


TargetType = Literal["datasource", "table", "field"]
DirectState = Literal["inherit", "include", "exclude"]


class ModelingScopeChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_type: TargetType
    datasource_id: int = Field(gt=0)
    table_schema_id: int | None = Field(default=None, gt=0)
    table_name: str | None = Field(default=None, max_length=500)
    field_key: str | None = Field(default=None, max_length=512)
    field_name: str | None = Field(default=None, max_length=255)
    direct_state: DirectState
    reason: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_target_and_reason(self):
        if self.target_type in {"table", "field"} and not (
            self.table_schema_id or (self.table_name and self.table_name.strip())
        ):
            raise ValueError("表或字段范围变更必须提供 table_schema_id 或 table_name")
        if self.target_type == "field" and not (
            (self.field_key and self.field_key.strip())
            or (self.field_name and self.field_name.strip())
        ):
            raise ValueError("字段范围变更必须提供 field_key 或 field_name")
        # 原因只做留痕，不做门禁（2026-09-16 用户拍板）：排除或参与例外都不再强制填写原因，
        # 前端也就不需要「先填原因才能保存」这一步。
        self.reason = str(self.reason or "").strip() or None
        return self


class ModelingScopeImpactRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    changes: list[ModelingScopeChange] = Field(min_length=1, max_length=2000)


class ModelingScopeUpdateRequest(ModelingScopeImpactRequest):
    decision_ref: str | None = Field(default=None, max_length=100)
    decision: Literal["apply_with_pending"] | None = None
    # impact_hash 可选（2026-09-16 用户拍板）：不带 hash 表示「未先预览、直接保存」，
    # 服务端会在同一事务里自己算一遍影响再落库；带了 hash 仍做「预览后事实已变」的校验。
    impact_hash: str | None = Field(default=None, min_length=64, max_length=64)


class ModelingScopeConflictResolutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    action: Literal[
        "keep_as_include_exception",
        "suppress_mapping",
        "reactivate_mapping",
    ]
    mapping_ids: list[int] = Field(min_length=1, max_length=500)
    reason: str = Field(min_length=1, max_length=2000)


class ModelingScopeStaleRuleResolutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    action: Literal["delete", "rebind"]
    stale_rule_id: int = Field(gt=0)
    target: ModelingScopeChange | None = None
    impact_hash: str | None = Field(default=None, min_length=64, max_length=64)
    reason: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def require_rebind_target(self):
        if self.action == "rebind" and self.target is None:
            raise ValueError("重新绑定 stale 规则必须提供 target")
        if self.action == "rebind" and not self.impact_hash:
            raise ValueError("重新绑定 stale 规则必须提供 impact_hash")
        return self


class ModelingScopeItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    resource_key: str
    parent_key: str | None = None
    target_type: TargetType
    datasource_id: int
    table_schema_id: int | None = None
    table_name: str | None = None
    table_ref: str | None = None
    schema_name: str | None = None
    field_name: str | None = None
    field_key: str | None = None
    display_name: str | None = None
    direct_state: DirectState
    effective_state: Literal["include", "exclude"]
    inherited_from: str | None = None
    descendant_state: Literal["all_included", "all_excluded", "mixed"] | None = None
    reason: str | None = None


class ModelingScopeResponse(BaseModel):
    project_id: int
    revision: int
    scope_hash: str
    inline_preview: bool = True
    can_edit: bool = False
    items: list[ModelingScopeItem] = Field(default_factory=list)
    stale_rules: list[dict[str, Any]] = Field(default_factory=list)
    suppressed_mappings: list[dict[str, Any]] = Field(default_factory=list)
    conflicts: list[dict[str, Any]] = Field(default_factory=list)
    conflict_summary: dict[str, int] = Field(default_factory=dict)


__all__ = [
    "ModelingScopeChange",
    "ModelingScopeConflictResolutionRequest",
    "ModelingScopeImpactRequest",
    "ModelingScopeItem",
    "ModelingScopeResponse",
    "ModelingScopeStaleRuleResolutionRequest",
    "ModelingScopeUpdateRequest",
]
