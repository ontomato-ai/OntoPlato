"""Provider-neutral contracts for online API sources."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Mapping, Optional


class SourceCapability(str, Enum):
    TEST = "test"
    DISCOVER = "discover"
    SCHEMA = "schema"
    PREVIEW = "preview"
    SNAPSHOT_READ = "snapshot_read"
    INCREMENTAL_READ = "incremental_read"
    IDENTITY_INVENTORY = "identity_inventory"
    DELETE_STREAM = "delete_stream"


class ChangeOperation(str, Enum):
    UPSERT = "upsert"
    DELETE = "delete"


@dataclass(frozen=True)
class SourceResource:
    resource_id: str
    name: str
    resource_type: str
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SourceField:
    field_id: str
    name: str
    normalized_type: str
    source_key: Optional[str] = None
    source_type: Any = None
    nullable: bool = True
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SourceSchema:
    resource_id: str
    name: str
    fields: list[SourceField]
    identity_field: str
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChangeEnvelope:
    record_id: str
    operation: ChangeOperation
    data: Mapping[str, Any]
    occurred_at: Optional[datetime] = None
    source_cursor: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ReadRequest:
    resource_id: str
    page_size: int = 1000
    page_token: Optional[Mapping[str, Any]] = None
    committed_cursor: Optional[Mapping[str, Any]] = None
    lower_bound: Optional[str] = None
    upper_bound: Optional[str] = None
    fields: tuple[str, ...] = ()
    preview_filters: tuple[Mapping[str, Any], ...] = ()
    preview_fields: tuple[str, ...] = ()
    preview_sort: tuple[Mapping[str, Any], ...] = ()
    preview_query: bool = False


@dataclass(frozen=True)
class ReadPage:
    records: list[ChangeEnvelope]
    candidate_cursor: Mapping[str, Any]
    has_more: bool
    next_page_token: Optional[Mapping[str, Any]] = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

