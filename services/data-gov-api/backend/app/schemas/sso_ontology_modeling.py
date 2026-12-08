"""Request contracts for the authenticated Wenshu ontology entry."""

from typing import Any

from pydantic import BaseModel, Field


class NamespaceBindingCreate(BaseModel):
    project_id: int
    metadata: dict[str, Any] = Field(default_factory=dict)


class NamespaceBindingRebind(BaseModel):
    project_id: int
    version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=500)
    confirmed: bool


class NamespaceBindingStatusChange(BaseModel):
    status: str
    version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=500)
