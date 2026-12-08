"""Project-scoped control-plane state for online API source synchronization."""
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)

from app.database import Base
from app.time_utils import utc_now


class DataSourceSecret(Base):
    __tablename__ = "datasource_secrets"

    id = Column(Integer, primary_key=True, autoincrement=True)
    secret_ref = Column(String(100), nullable=False, unique=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=True, unique=True)
    connector_key = Column(String(100), nullable=False)
    encrypted_payload = Column(Text, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class ApiProviderDefinition(Base):
    """Project-scoped declarative API contract authored in the workbench."""

    __tablename__ = "api_provider_definitions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    provider_key = Column(String(100), nullable=False)
    provider_version = Column(String(50), nullable=False, default="1")
    label = Column(String(200), nullable=False)
    protocol = Column(String(50), nullable=False, default="rest_json")
    runtime_kind = Column(String(80), nullable=False, default="declarative_rest_json")
    form_schema = Column(JSON, nullable=False, default=dict)
    runtime_spec = Column(JSON, nullable=False, default=dict)
    capabilities = Column(JSON, nullable=False, default=list)
    credential_ref = Column(String(100), nullable=True, index=True)
    status = Column(String(32), nullable=False, default="active", index=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("project_id", "provider_key", name="uq_api_provider_definition_project_key"),
        Index("idx_api_provider_definition_project_status", "project_id", "status"),
    )


class ApiSourceOnboardingDraft(Base):
    """Resumable, project-scoped draft for AI-assisted API onboarding.

    A draft is deliberately separate from ``ApiProviderDefinition``: probing
    and document interpretation may be incomplete, while a Provider definition
    is the immutable runtime contract used by data access and data-sync.
    """

    __tablename__ = "api_source_onboarding_drafts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    draft_id = Column(String(100), nullable=False, unique=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    owner_user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    conversation_id = Column(String(100), nullable=True, index=True)
    status = Column(String(40), nullable=False, default="draft", index=True)
    label = Column(String(200), nullable=False)
    candidate_spec = Column(JSON, nullable=False, default=dict)
    source_materials = Column(JSON, nullable=False, default=dict)
    evidence = Column(JSON, nullable=False, default=dict)
    probe_summary = Column(JSON, nullable=False, default=dict)
    credential_ref = Column(String(100), nullable=True, index=True)
    oauth_state = Column(String(160), nullable=True, unique=True, index=True)
    oauth_config = Column(JSON, nullable=False, default=dict)
    provider_definition_id = Column(Integer, ForeignKey("api_provider_definitions.id", ondelete="SET NULL"), nullable=True, index=True)
    datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True, index=True)
    expires_at = Column(DateTime, nullable=True, index=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("idx_api_source_onboarding_project_status", "project_id", "status"),
    )


class ApiSourceResourceBinding(Base):
    __tablename__ = "api_source_resource_bindings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False, index=True)
    # ``connector_key`` identifies the stable runtime boundary (``http_api``).
    # Provider identity is kept separately so adding a provider never creates a
    # new top-level datasource type.  These columns remain nullable while old
    # bindings are migrated and read through the legacy compatibility path.
    connector_key = Column(String(100), nullable=False)
    connector_version = Column(String(50), nullable=False)
    provider_key = Column(String(100), nullable=True)
    provider_version = Column(String(50), nullable=True)
    remote_resource_id = Column(String(500), nullable=False)
    resource_name = Column(String(500), nullable=False)
    schema_snapshot = Column(JSON, nullable=False, default=dict)
    schema_fingerprint = Column(String(128), nullable=True)
    capability_report = Column(JSON, nullable=False, default=dict)
    status = Column(String(32), nullable=False, default="ready")
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("datasource_id", "remote_resource_id", name="uq_api_source_binding_resource"),
    )


class ApiSourceSyncPolicy(Base):
    __tablename__ = "api_source_sync_policies"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    resource_binding_id = Column(Integer, ForeignKey("api_source_resource_bindings.id", ondelete="CASCADE"), nullable=False, index=True)
    # 一个策略可以覆盖同一数据源的多张表，并由一次派发生成一次同步批次。
    # ``resource_binding_id`` 保留为第一张表的兼容主键，旧记录继续可读。
    resource_binding_ids = Column(JSON, nullable=False, default=list)
    name = Column(String(200), nullable=False)
    status = Column(String(40), nullable=False, default="paused", index=True)
    cron_expression = Column(String(100), nullable=False)
    timezone = Column(String(100), nullable=False, default="Asia/Shanghai")
    next_run_at = Column(DateTime, nullable=True, index=True)
    read_mode = Column(String(32), nullable=False, default="incremental")
    overlap_seconds = Column(Integer, nullable=False, default=300)
    safety_delay_seconds = Column(Integer, nullable=False, default=60)
    inventory_cron = Column(String(100), nullable=True)
    delete_missing_confirmations = Column(Integer, nullable=False, default=2)
    delete_max_count = Column(Integer, nullable=False, default=1000)
    delete_max_ratio = Column(Integer, nullable=False, default=20)
    full_mirror = Column(Boolean, nullable=False, default=False)
    target_ids = Column(JSON, nullable=False, default=list)
    namespace_id = Column(Integer, nullable=True)
    mapping_release_candidate_id = Column(Integer, nullable=True)
    blocked_reason = Column(Text, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class ApiSourceCheckpoint(Base):
    __tablename__ = "api_source_checkpoints"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    policy_id = Column(Integer, ForeignKey("api_source_sync_policies.id", ondelete="CASCADE"), nullable=False, unique=True)
    committed_version = Column(Integer, nullable=False, default=0)
    committed_cursor = Column(JSON, nullable=False, default=dict)
    committed_batch_id = Column(BigInteger, nullable=True)
    candidate_cursor = Column(JSON, nullable=True)
    candidate_batch_id = Column(BigInteger, nullable=True)
    committed_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class ApiSourceRecordInventory(Base):
    __tablename__ = "api_source_record_inventory"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    resource_binding_id = Column(Integer, ForeignKey("api_source_resource_bindings.id", ondelete="CASCADE"), nullable=False)
    record_id = Column(String(1000), nullable=False)
    payload_hash = Column(String(128), nullable=True)
    state = Column(String(32), nullable=False, default="active")
    missing_count = Column(Integer, nullable=False, default=0)
    first_seen_at = Column(DateTime, nullable=False, default=utc_now)
    last_seen_at = Column(DateTime, nullable=False, default=utc_now)
    deleted_at = Column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("resource_binding_id", "record_id", name="uq_api_source_inventory_record"),
        Index("idx_api_source_inventory_state", "resource_binding_id", "state"),
    )


class ApiSourceRecordLineage(Base):
    __tablename__ = "api_source_record_lineage"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    resource_binding_id = Column(Integer, ForeignKey("api_source_resource_bindings.id", ondelete="CASCADE"), nullable=False)
    source_record_id = Column(String(1000), nullable=False)
    target_id = Column(Integer, nullable=False)
    contribution_type = Column(String(32), nullable=False)
    target_identity = Column(JSON, nullable=False)
    status = Column(String(32), nullable=False, default="active")
    release_batch_id = Column(BigInteger, nullable=False)
    retired_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        Index("idx_api_source_lineage_record", "resource_binding_id", "source_record_id", "status"),
    )


class ApiSourceSyncDispatch(Base):
    __tablename__ = "api_source_sync_dispatches"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    policy_id = Column(Integer, ForeignKey("api_source_sync_policies.id", ondelete="CASCADE"), nullable=False, index=True)
    scheduled_for = Column(DateTime, nullable=False)
    status = Column(String(32), nullable=False, default="pending")
    release_batch_id = Column(BigInteger, nullable=True)
    window = Column(JSON, nullable=False, default=dict)
    release_payload = Column(JSON, nullable=False, default=dict)
    attempt_count = Column(Integer, nullable=False, default=0)
    lease_until = Column(DateTime, nullable=True, index=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("policy_id", "scheduled_for", name="uq_api_source_dispatch_schedule"),
    )


__all__ = [
    "ApiProviderDefinition",
    "ApiSourceOnboardingDraft",
    "ApiSourceCheckpoint",
    "ApiSourceRecordInventory",
    "ApiSourceRecordLineage",
    "ApiSourceResourceBinding",
    "ApiSourceSyncDispatch",
    "ApiSourceSyncPolicy",
    "DataSourceSecret",
]
