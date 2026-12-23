"""Signed, entry-scoped modeling operations. These are not login credentials."""
import base64
import hashlib
import hmac
import json
import time
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

PositiveId = Annotated[int, Field(strict=True, ge=1, le=2147483647)]
Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]


class Context(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["modeling_context"]


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: PositiveId
    ontology_id: PositiveId


class ReadLayout(Scope):
    operation: Literal["read_graph_layout"]
    view_key: str = Field(max_length=200, pattern=r"^(?:default|gewu-working|manual-union-v1-[^\s/]+)$")


class ReadComposition(Scope):
    operation: Literal["read_composition_drafts"]


class ReadOntologyModel(Scope):
    operation: Literal["read_ontology_model"]


class ReadMappings(Scope):
    operation: Literal["read_field_mappings"]


class Source(Scope):
    operation: Literal["manual_modeling_draft", "direct_mapping_proposal"]
    datasource_id: PositiveId


class Draft(Scope):
    operation: Literal["read_modeling_draft", "preview_modeling_draft"]
    draft_id: UUID


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    objects: list[dict[str, Any]] = Field(min_length=1, max_length=500)
    domains: list[dict[str, Any]] = Field(default_factory=list)
    include_relationships: bool = False
    scope_hash: str = Field(default="", max_length=256)


class Save(Scope):
    operation: Literal["save_modeling_draft"]
    draft_id: UUID
    confirmed: Literal[True]
    expected_revision: int = Field(strict=True, ge=0, le=2147483646)
    payload: Payload


class Execution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: UUID
    run_id: UUID | None = None


class SessionRead(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["read_session_draft", "preview_session_draft"]


class Generate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["generate_session_draft"]
    datasource_id: PositiveId
    table_names: list[Annotated[str, Field(min_length=1, max_length=255)]] = Field(min_length=1, max_length=20)
    decision: Literal["core_object", "event_or_fact_object"]
    reason: str = Field(min_length=1, max_length=1000, pattern=r"\S")
    scope_hash: str = Field(min_length=1, max_length=256)
    expected_revision: int = Field(strict=True, ge=0, le=2147483646)


class Isolation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    domain: Identifier
    user: Identifier
    project_id: int = Field(strict=True, gt=1)
    ontology_id: int = Field(strict=True, gt=1)
    datasource_ids: list[PositiveId] = Field(min_length=1)


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")
    aud: Literal["gewu.modeling.v1"]
    domain: Identifier
    user: Identifier
    request_id: UUID
    execution: Execution | None = None
    input: Context | ReadLayout | ReadComposition | ReadOntologyModel | ReadMappings | Source | Draft | Save | Generate | SessionRead = Field(discriminator="operation")


def isolation_for(claims: Request, policy: str) -> Isolation | None:
    if claims.execution and not isinstance(claims.input, (Context, Generate, SessionRead)):
        raise HTTPException(403, "Operation not available in an agent session")
    if isinstance(claims.input, (Generate, SessionRead)) and not claims.execution:
        raise HTTPException(403, "A bound session is required")
    if isinstance(claims.input, Generate) and not claims.execution.run_id:
        raise HTTPException(403, "An active run is required")
    if not policy and not claims.execution and not isinstance(claims.input, Save):
        return None
    try:
        scope = Isolation.model_validate_json(policy)
    except ValueError:
        raise HTTPException(503, "Isolated modeling is not configured") from None
    if (scope.domain, scope.user) != (claims.domain, claims.user):
        raise HTTPException(403, "Session not authorized for isolated modeling")
    if isinstance(claims.input, Scope) and (claims.input.project_id, claims.input.ontology_id) != (
            scope.project_id, scope.ontology_id):
        raise HTTPException(403, "Outside the isolated project")
    return scope


def operation_key(secret: bytes) -> bytes:
    """Keep modeling assertions distinct from login and membership assertions."""
    if len(secret) < 32:
        raise HTTPException(503, "Platform bridge unavailable")
    return hmac.digest(secret, b"ontoplato/datagov/gewu.modeling.v1", "sha256").hex().encode("ascii")


def verify_operation(assertion: str, secret: bytes) -> Request:
    if len(secret) < 32:
        raise HTTPException(503, "Modeling operations unavailable")
    try:
        body, expires, signature = assertion.split(".")
        expected = hmac.digest(secret, f"{body}.{expires}".encode("ascii"), "sha256").hex()
        if not hmac.compare_digest(expected, signature) or not 0 < int(expires) - int(time.time()) <= 30:
            raise ValueError()
        return Request.model_validate(json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))))
    except (ValueError, TypeError, RecursionError):
        raise HTTPException(403, "Invalid operation") from None


async def execute_draft(db, op: Draft | Save, user_id: int, *, service, lock):
    key = "gewu-" + hashlib.sha256(f"{user_id}:{op.draft_id}".encode()).hexdigest()
    scope = dict(project_id=op.project_id, ontology_id=op.ontology_id, draft_key=key)
    if isinstance(op, Save):
        # Serialize first creation too: the legacy service treats revision zero as unconditional.
        await lock(db, op.project_id, op.ontology_id)
    current = await service.read_draft(db, **scope)
    row = current["draft"] if current.get("draft_exists") else None
    if row and (row["created_by"] != user_id or row["project_id"] != op.project_id):
        raise HTTPException(403, "Draft access denied")
    if op.operation == "read_modeling_draft":
        return current
    if op.operation == "preview_modeling_draft":
        return await service.compile_draft(db, **scope, record_preview=False)
    if op.expected_revision != (row["revision"] if row else 0):
        raise HTTPException(409, "Stale draft")
    result = await service.save_draft(
        db, **scope, user_id=user_id, expected_revision=op.expected_revision,
        payload=op.payload.model_dump(exclude_unset=True), merge=True,
    )
    if result.get("conflict"):
        raise HTTPException(409, "Stale draft")
    return result
