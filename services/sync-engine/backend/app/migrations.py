from __future__ import annotations

from dataclasses import dataclass
from . import checkpoint_outbox_migration as _checkpoint_outbox
from . import target_index_migration as _target_index
from .targets.preflight_profiles import MIGRATION as _target_profiles


@dataclass(frozen=True)
class Migration:
    version: str
    statements: tuple[str, ...]


_BASELINE_STATEMENTS = (
    """
    create table publish_targets (
      id bigserial primary key,
      project_id bigint not null,
      target_key text not null,
      name text not null,
      target_type text not null,
      endpoint text not null,
      auth_type text not null,
      auth_config text not null default '{}',
      config text not null default '{}',
      is_primary integer not null default 0,
      is_active integer not null default 1,
      last_test_status text default 'unknown',
      created_at text not null,
      updated_at text not null,
      unique(project_id, target_key)
    )
    """,
    """
    create table release_batches (
      id bigserial primary key,
      project_id bigint not null,
      batch_code text not null unique,
      name text not null,
      source_type text not null,
      scope_type text not null,
      scope_config text not null default '{}',
      target_summary text not null default '[]',
      status text not null,
      progress_percent integer not null default 0,
      namespace_id bigint,
      namespace_name text,
      error_message text,
      started_at text,
      completed_at text,
      created_at text not null,
      updated_at text not null
    )
    """,
    """
    create table release_logs (
      id bigserial primary key,
      batch_id bigint not null references release_batches(id) on delete cascade,
      task_id bigint,
      level text not null,
      message text not null,
      payload text,
      created_at text not null
    )
    """,
    """
    create table release_tasks (
      id bigserial primary key,
      batch_id bigint not null references release_batches(id) on delete cascade,
      target_id bigint,
      task_code text not null unique,
      task_type text not null,
      status text not null,
      step_index integer not null default 0,
      step_total integer not null default 0,
      progress_percent integer not null default 0,
      runtime_summary text not null default '{}',
      error_message text,
      started_at text,
      completed_at text,
      created_at text not null,
      updated_at text not null
    )
    """,
    """
    create table release_artifacts (
      id bigserial primary key,
      batch_id bigint not null references release_batches(id) on delete cascade,
      artifact_type text not null,
      artifact_key text not null,
      artifact_version text not null,
      content text not null,
      artifact_metadata text not null default '{}',
      created_at text not null
    )
    """,
    """
    create table release_results (
      id bigserial primary key,
      batch_id bigint not null references release_batches(id) on delete cascade,
      task_id bigint,
      target_id bigint,
      success integer not null,
      summary text not null default '{}',
      warning_summary text not null default '[]',
      error_summary text not null default '[]',
      verification_summary text not null default '{}',
      result_uri text,
      created_at text not null
    )
    """,
    """
    create table class_progress (
      id bigserial primary key,
      release_batch_id bigint not null references release_batches(id) on delete cascade,
      release_task_id bigint,
      class_name text not null,
      class_label text,
      class_type text not null,
      total_rows bigint not null default 0,
      processed_rows bigint not null default 0,
      failed_rows bigint not null default 0,
      status text not null,
      error_message text,
      created_at text not null,
      updated_at text not null
    )
    """,
    """
    create table sync_rules (
      id bigserial primary key,
      rule_id text not null unique,
      target text not null,
      scenario text not null,
      rule_payload text not null,
      is_active integer not null default 1,
      created_at text not null,
      updated_at text not null
    )
    """,
    """
    create table plugin_contexts (
      project_id bigint primary key,
      source text not null,
      context_payload text not null,
      created_at text not null,
      updated_at text not null
    )
    """,
    """
    create table namespaces (
      id bigserial primary key,
      project_id bigint not null,
      name text not null,
      display_name text,
      description text,
      target_id bigint,
      is_default integer not null default 0,
      is_active integer not null default 1,
      config text not null default '{}',
      created_at text not null,
      updated_at text not null,
      unique(project_id, name)
    )
    """,
    """
    create table manual_export_records (
      id bigserial primary key,
      project_id bigint not null,
      namespace text not null,
      namespace_id bigint,
      artifacts text not null default '[]',
      created_at text not null
    )
    """,
    """
    create table remote_operations (
      id bigserial primary key,
      operation_code text not null unique,
      project_id bigint not null,
      namespace_id bigint,
      namespace_name text,
      target_id bigint,
      operation_type text not null,
      operation_name text not null,
      target_kind text,
      target_name text,
      risk_level text not null default 'L1',
      status text not null,
      preview_content_type text,
      preview_filename text,
      preview_text text,
      preview_payload text not null default '{}',
      summary text not null default '{}',
      result_payload text not null default '{}',
      error_message text,
      created_at text not null,
      started_at text,
      completed_at text
    )
    """,
    """
    create table onn_sync_runs (
      id bigserial primary key,
      project_id bigint not null,
      run_code text not null unique,
      run_mode text not null,
      status text not null,
      progress_percent integer not null default 0,
      selected_steps text not null default '[]',
      namespace_id bigint,
      target_id bigint,
      summary text not null default '{}',
      error_message text,
      created_at text not null,
      started_at text,
      completed_at text,
      updated_at text not null
    )
    """,
    """
    create table onn_sync_run_steps (
      id bigserial primary key,
      run_id bigint not null references onn_sync_runs(id) on delete cascade,
      project_id bigint not null,
      step_key text not null,
      label text not null,
      status text not null,
      progress_percent integer not null default 0,
      step_index integer not null,
      summary text not null default '{}',
      result_payload text not null default '{}',
      error_message text,
      started_at text,
      completed_at text,
      created_at text not null,
      updated_at text not null
    )
    """,
    """
    create table llm_structuring_cache_entries (
      id bigserial primary key,
      project_id bigint not null,
      datasource_id bigint,
      dataset_key text not null,
      record_key_hash text not null,
      rule_fingerprint text not null,
      input_fingerprint text not null,
      compatibility_version text not null,
      status text not null,
      output_values jsonb not null default '{}'::jsonb,
      evidence jsonb not null default '{}'::jsonb,
      confidence jsonb not null default '{}'::jsonb,
      model_audit jsonb not null default '{}'::jsonb,
      usage_payload jsonb not null default '{}'::jsonb,
      validation_payload jsonb not null default '{}'::jsonb,
      lease_owner text,
      lease_until timestamptz,
      hit_count bigint not null default 0,
      last_hit_at timestamptz,
      created_at timestamptz not null default now(),
      updated_at timestamptz not null default now(),
      unique(project_id, dataset_key, record_key_hash, rule_fingerprint, input_fingerprint, compatibility_version)
    )
    """,
    """
    create table llm_structuring_cache_runs (
      id bigserial primary key,
      batch_id bigint references release_batches(id) on delete cascade,
      project_id bigint not null,
      rule_fingerprint text,
      cache_hits bigint not null default 0,
      cache_misses bigint not null default 0,
      generated_rows bigint not null default 0,
      failed_rows bigint not null default 0,
      saved_llm_calls bigint not null default 0,
      summary jsonb not null default '{}'::jsonb,
      created_at timestamptz not null default now(),
      updated_at timestamptz not null default now()
    )
    """,
    "create index idx_publish_targets_project on publish_targets(project_id, is_active)",
    "create index idx_release_batches_project on release_batches(project_id, id desc)",
    "create index idx_release_tasks_batch on release_tasks(batch_id, id)",
    "create index idx_release_logs_batch on release_logs(batch_id, id desc)",
    "create index idx_release_artifacts_batch on release_artifacts(batch_id, id)",
    "create index idx_cache_lookup on llm_structuring_cache_entries(project_id, dataset_key, rule_fingerprint, record_key_hash)",
    "create index idx_cache_status_lease on llm_structuring_cache_entries(status, lease_until)",
)


_INCREMENTAL_SYNC_STATEMENTS = (
    """
    create table m3_class_sync_state (
      id bigserial primary key,
      project_id bigint not null,
      target_id bigint not null default 0,
      namespace_name text not null,
      class_name text not null,
      schema_signature text not null,
      schema_fields jsonb not null default '[]'::jsonb,
      last_batch_id bigint,
      last_verified_at timestamptz,
      created_at timestamptz not null default now(),
      updated_at timestamptz not null default now(),
      unique(project_id, target_id, namespace_name, class_name)
    )
    """,
    """
    create table m3_object_sync_state (
      id bigserial primary key,
      project_id bigint not null,
      target_id bigint not null default 0,
      namespace_name text not null,
      class_name text not null,
      object_id text not null,
      row_hash text not null,
      field_hashes jsonb not null default '{}'::jsonb,
      schema_signature text not null,
      is_active integer not null default 1,
      last_batch_id bigint,
      last_verified_at timestamptz,
      created_at timestamptz not null default now(),
      updated_at timestamptz not null default now(),
      unique(project_id, target_id, namespace_name, class_name, object_id)
    )
    """,
    """
    create table m3_relation_sync_state (
      id bigserial primary key,
      project_id bigint not null,
      target_id bigint not null default 0,
      namespace_name text not null,
      relation_name text not null,
      source_id text not null,
      target_object_id text not null,
      identity_hash text not null,
      is_active integer not null default 1,
      last_batch_id bigint,
      last_verified_at timestamptz,
      created_at timestamptz not null default now(),
      updated_at timestamptz not null default now(),
      unique(project_id, target_id, namespace_name, identity_hash)
    )
    """,
    """
    create table m3_sync_failures (
      id bigserial primary key,
      project_id bigint not null,
      target_id bigint not null default 0,
      namespace_name text not null,
      batch_id bigint,
      task_id bigint,
      entity_kind text not null,
      entity_name text not null,
      row_ref text,
      field_name text,
      error_code text not null,
      error_message text not null,
      created_at timestamptz not null default now()
    )
    """,
)


_PUBLISHING_RUNTIME_STATEMENTS = (
    "alter table release_batches add column manifest_id text",
    "alter table release_batches add column manifest_checksum text",
    """
    create table release_jobs (
      id bigserial primary key,
      project_id bigint not null,
      batch_id bigint not null unique references release_batches(id) on delete cascade,
      status text not null default 'queued',
      payload text not null default '{}',
      attempt_count integer not null default 0,
      max_attempts integer not null default 3,
      available_at timestamptz not null default now(),
      lease_owner text,
      lease_until timestamptz,
      error_message text,
      started_at timestamptz,
      completed_at timestamptz,
      created_at timestamptz not null default now(),
      updated_at timestamptz not null default now()
    )
    """,
    """
    create table sync_event_outbox (
      id bigserial primary key,
      project_id bigint not null,
      release_batch_id bigint references release_batches(id) on delete cascade,
      event_type text not null,
      sequence_no bigint not null,
      payload jsonb not null default '{}'::jsonb,
      published_at timestamptz,
      created_at timestamptz not null default now(),
      unique(release_batch_id, sequence_no)
    )
    """,
    "create index idx_release_jobs_claim on release_jobs(status, available_at, lease_until, id)",
    "create index idx_sync_event_outbox_pending on sync_event_outbox(published_at, id)",
)


_M3_IDENTITY_STATEMENTS = (
    "alter table m3_class_sync_state add column identity_signature text",
    "alter table m3_class_sync_state add column identity_rule jsonb not null default '{}'::jsonb",
)


_ONN_RUN_CONTEXT_STATEMENTS = (
    "alter table onn_sync_runs add column publish_input_full text not null default '{}'",
)


_MANUAL_EXPORT_JOB_STATEMENTS = (
    "alter table manual_export_records add column status text not null default 'completed'",
    "alter table manual_export_records add column progress_percent integer not null default 100",
    "alter table manual_export_records add column request_payload text not null default '{}'",
    "alter table manual_export_records add column auth_header_encrypted text",
    "alter table manual_export_records add column runtime_context_url text",
    "alter table manual_export_records add column error_detail text not null default '{}'",
    "alter table manual_export_records add column error_message text",
    "alter table manual_export_records add column started_at timestamptz",
    "alter table manual_export_records add column completed_at timestamptz",
    "alter table manual_export_records add column updated_at timestamptz not null default now()",
    "update manual_export_records set completed_at=created_at::timestamptz, updated_at=created_at::timestamptz where status='completed'",
    """
    create table manual_export_artifacts (
      id bigserial primary key,
      record_id bigint not null references manual_export_records(id) on delete cascade,
      artifact_key text not null,
      artifact_type text not null default 'mql',
      label text not null,
      filename text not null,
      metadata jsonb not null default '{}'::jsonb,
      byte_size bigint not null default 0,
      chunk_count integer not null default 0,
      created_at timestamptz not null default now(),
      unique(record_id, artifact_key)
    )
    """,
    """
    create table manual_export_artifact_chunks (
      id bigserial primary key,
      artifact_id bigint not null references manual_export_artifacts(id) on delete cascade,
      chunk_index integer not null,
      content text not null,
      byte_size bigint not null default 0,
      created_at timestamptz not null default now(),
      unique(artifact_id, chunk_index)
    )
    """,
    """
    insert into manual_export_artifacts
    (record_id,artifact_key,artifact_type,label,filename,metadata,byte_size,chunk_count,created_at)
    select records.id,
           artifact.value ->> 'key',
           coalesce(artifact.value ->> 'type', 'mql'),
           coalesce(artifact.value ->> 'label', artifact.value ->> 'key'),
           coalesce(artifact.value ->> 'filename', (artifact.value ->> 'key') || '.mql'),
           artifact.value - 'content' - 'key' - 'type' - 'label' - 'filename',
           octet_length(convert_to(coalesce(artifact.value ->> 'content', ''), 'UTF8')),
           1,
           records.created_at::timestamptz
    from manual_export_records records
    cross join lateral jsonb_array_elements(records.artifacts::jsonb) artifact(value)
    where jsonb_typeof(records.artifacts::jsonb)='array'
      and artifact.value ? 'key'
    on conflict(record_id, artifact_key) do nothing
    """,
    """
    insert into manual_export_artifact_chunks
    (artifact_id,chunk_index,content,byte_size,created_at)
    select stored.id,
           0,
           coalesce(source.value ->> 'content', ''),
           octet_length(convert_to(coalesce(source.value ->> 'content', ''), 'UTF8')),
           records.created_at::timestamptz
    from manual_export_records records
    cross join lateral jsonb_array_elements(records.artifacts::jsonb) source(value)
    join manual_export_artifacts stored
      on stored.record_id=records.id and stored.artifact_key=source.value ->> 'key'
    where jsonb_typeof(records.artifacts::jsonb)='array'
    on conflict(artifact_id, chunk_index) do nothing
    """,
    "update manual_export_records set artifacts='[]' where artifacts <> '[]'",
    "create index idx_manual_export_records_project on manual_export_records(project_id, id desc)",
    "create index idx_manual_export_records_claim on manual_export_records(status, id)",
    "create index idx_manual_export_chunks_stream on manual_export_artifact_chunks(artifact_id, chunk_index)",
)


_STREAMING_PIPELINE_STATEMENTS = (
    """
    create table pipeline_runs (
      run_id text primary key,
      project_id bigint not null,
      release_batch_id bigint,
      plan_id text not null,
      plan_checksum text not null,
      status text not null default 'staging',
      created_at timestamptz not null default now(),
      updated_at timestamptz not null default now()
    )
    """,
    """
    create table pipeline_checkpoints (
      run_id text not null references pipeline_runs(run_id) on delete cascade,
      scan_id text not null,
      last_row_index bigint not null default -1,
      last_row_key text,
      processed_rows bigint not null default 0,
      status text not null default 'running',
      updated_at timestamptz not null default now(),
      primary key(run_id, scan_id)
    )
    """,
    """
    create table pipeline_objects (
      run_id text not null references pipeline_runs(run_id) on delete cascade,
      class_name text not null,
      object_id text not null,
      values jsonb not null default '{}'::jsonb,
      status text not null default 'ready',
      conflict_fields jsonb not null default '[]'::jsonb,
      datasource_id bigint not null,
      table_name text not null,
      first_row_index bigint not null,
      last_row_index bigint not null,
      row_state text not null default 'active',
      created_at timestamptz not null default now(),
      updated_at timestamptz not null default now(),
      primary key(run_id, class_name, object_id)
    )
    """,
    """
    create table pipeline_relations (
      run_id text not null references pipeline_runs(run_id) on delete cascade,
      relationship_key text not null,
      identity_hash text not null,
      edge_name text not null,
      from_class text not null,
      to_class text not null,
      from_id text not null,
      to_id text not null,
      datasource_id bigint not null,
      table_name text not null,
      row_index bigint not null,
      created_at timestamptz not null default now(),
      primary key(run_id, relationship_key, identity_hash)
    )
    """,
    """
    create table pipeline_failures (
      id bigserial primary key,
      run_id text not null references pipeline_runs(run_id) on delete cascade,
      scan_id text not null,
      row_index bigint not null,
      code text not null,
      message text not null,
      mapping_definition_id text,
      details jsonb not null default '{}'::jsonb,
      created_at timestamptz not null default now()
    )
    """,
    "create index idx_pipeline_objects_stream on pipeline_objects(run_id, status, class_name, object_id)",
    "create index idx_pipeline_relations_stream on pipeline_relations(run_id, relationship_key, identity_hash)",
    "create index idx_pipeline_failures_run on pipeline_failures(run_id, id)",
)


_PIPELINE_SINK_CHECKPOINT_STATEMENTS = (
    """
    create table pipeline_sink_checkpoints (
      run_id text not null references pipeline_runs(run_id) on delete cascade,
      target_key text not null,
      record_kind text not null,
      last_key text not null default '[]',
      processed_rows bigint not null default 0,
      status text not null default 'running',
      updated_at timestamptz not null default now(),
      primary key(run_id, target_key, record_kind)
    )
    """,
)


_PIPELINE_SINK_CHECKPOINT_OUTCOMES_STATEMENTS = (
    "alter table pipeline_sink_checkpoints add column succeeded_rows bigint not null default 0",
    "alter table pipeline_sink_checkpoints add column failed_rows bigint not null default 0",
    "update pipeline_sink_checkpoints set succeeded_rows=processed_rows, failed_rows=0",
)


_PIPELINE_RELATION_QUALITY_STATEMENTS = (
    """
    create table pipeline_relation_quality (
      run_id text not null references pipeline_runs(run_id) on delete cascade,
      relationship_key text not null,
      datasource_id bigint not null,
      table_name text not null,
      driver_row_count bigint not null default 0,
      blank_join_count bigint not null default 0,
      unmatched_join_count bigint not null default 0,
      endpoint_id_failure_count bigint not null default 0,
      materialized_relation_count bigint not null default 0,
      excluded_object_reference_count bigint not null default 0,
      required integer not null default 0,
      scan_scope text not null default 'full',
      created_at timestamptz not null default now(),
      updated_at timestamptz not null default now(),
      primary key(run_id, relationship_key)
    )
    """,
    "create index idx_pipeline_relation_quality_run on pipeline_relation_quality(run_id, relationship_key)",
)


_FILESYSTEM_EXPORT_STATEMENTS = (
    "delete from manual_export_records",
    "drop table manual_export_artifact_chunks",
    "drop table manual_export_artifacts",
    "alter table manual_export_records drop column artifacts",
    "alter table manual_export_records drop column auth_header_encrypted",
    "alter table manual_export_records drop column runtime_context_url",
    """
    create table manual_export_artifacts (
      id bigserial primary key,
      record_id bigint not null references manual_export_records(id) on delete cascade,
      artifact_key text not null,
      artifact_type text not null default 'mql',
      label text not null,
      filename text not null,
      storage_path text not null,
      content_type text not null default 'text/plain; charset=utf-8',
      metadata jsonb not null default '{}'::jsonb,
      byte_size bigint not null default 0,
      created_at timestamptz not null default now(),
      unique(record_id, artifact_key)
    )
    """,
)


_PUBLICATION_PLAN_CONTRACT_STATEMENTS = (
    "alter table onn_sync_runs drop column publish_input_full",
)


_PUBLICATION_PLAN_IDENTITY_STATEMENTS = (
    "alter table release_batches rename column manifest_id to plan_id",
    "alter table release_batches rename column manifest_checksum to plan_checksum",
)


_LLM_STRUCTURING_CANONICAL_OUTPUT_STATEMENTS = (
    "alter table llm_structuring_cache_entries drop column confidence",
)


_SYNC_EVENT_OUTBOX_LEASE_STATEMENTS = (
    "alter table sync_event_outbox add column claim_token text",
    "alter table sync_event_outbox add column claim_until timestamptz",
    "create index idx_sync_event_outbox_claim on sync_event_outbox(published_at, claim_until, id)",
)


_MANUAL_EXPORT_LEASE_STATEMENTS = (
    "alter table manual_export_records add column lease_owner text",
    "alter table manual_export_records add column lease_until timestamptz",
    "create index idx_manual_export_records_lease on manual_export_records(status, lease_until, id)",
)


_DROP_REDUNDANT_PIPELINE_RELATION_INDEX_STATEMENTS = (
    "drop index idx_pipeline_relations_stream",
)


_PIPELINE_CHECKPOINT_ROW_CURSOR_STATEMENTS = (
    "alter table pipeline_checkpoints add column if not exists last_row_key text",
)


_PIPELINE_OBJECT_ROW_STATE_STATEMENTS = (
    "alter table pipeline_objects add column if not exists row_state text not null default 'active'",
)

_PIPELINE_RELATION_ROW_STATE_STATEMENTS = (
    "alter table pipeline_relations add column if not exists row_state text not null default 'active'",
)

# 关系导出阶段 iter_relations 用双 JOIN（from/to 端点对象）过滤孤儿/冲突端点，
# 大文件下 550 万关系 × 2 次对象查找会成为主要耗时。此索引让 JOIN 直接命中
# (run_id, class_name, object_id) 且把 status 纳入索引（免堆回表）。
_PIPELINE_OBJECTS_ENDPOINT_INDEX_STATEMENTS = (
    "create index if not exists idx_pipeline_objects_endpoint "
    "on pipeline_objects(run_id, class_name, object_id, status)",
)


_DROP_PIPELINE_SINK_CHECKPOINT_OUTCOMES_STATEMENTS = (
    "alter table pipeline_sink_checkpoints drop column if exists succeeded_rows",
    "alter table pipeline_sink_checkpoints drop column if exists failed_rows",
)


_MQL_IMPORT_STATEMENTS = (
    """
    create table mql_import_records (
      id bigserial primary key,
      project_id bigint not null,
      target_id bigint,
      status text not null default 'queued',
      progress_percent integer not null default 0,
      mql_text text not null,
      statements_json text not null default '[]',
      last_success_index integer not null default 0,
      result_json text not null default '{}',
      error_message text,
      lease_owner text,
      lease_until timestamptz,
      started_at timestamptz,
      completed_at timestamptz,
      created_at timestamptz not null default now(),
      updated_at timestamptz not null default now()
    )
    """,
    "create index if not exists idx_mql_import_records_project on mql_import_records(project_id, id desc)",
    "create index if not exists idx_mql_import_records_claim on mql_import_records(status, id)",
    "create index if not exists idx_mql_import_records_lease on mql_import_records(status, lease_until, id)",
)



# 2026-09-20：M3 增量状态镜像表已被「远端回读 + 幂等 upsert + pipeline_sink_checkpoints」
# 取代（写入方 app/m3_sync_state.py 已删除、零生产调用），把废弃的表一并清掉。
# 历史 CREATE 语句保留在迁移历史里（迁移追加式），只用 drop 迁移收尾。
_DROP_M3_SYNC_STATE_STATEMENTS = (
    "drop table if exists m3_relation_sync_state",
    "drop table if exists m3_object_sync_state",
    "drop table if exists m3_class_sync_state",
    "drop table if exists m3_sync_failures",
)


_SYNC_EVENT_OUTBOX_DEAD_LETTER_STATEMENTS = (
    "alter table sync_event_outbox add column attempt_count integer not null default 0",
    "alter table sync_event_outbox add column last_error text",
    "alter table sync_event_outbox add column dead_lettered_at timestamptz",
    "create index idx_sync_event_outbox_dead_letter on sync_event_outbox(event_type, dead_lettered_at, id)",
)


# 2026-10-24：大库 200 万级失败运行后，启动/周期清理的 runs×staging exists 查询
# 会扫到分钟级；补清理路径索引，并把启动清理移出 lifespan（见 main.py）。
_PIPELINE_CLEANUP_INDEX_STATEMENTS = (
    "create index if not exists idx_pipeline_runs_cleanup on pipeline_runs(updated_at, run_id)",
    "create index if not exists idx_pipeline_runs_project_created on pipeline_runs(project_id, created_at desc)",
    "create index if not exists idx_pipeline_checkpoints_run on pipeline_checkpoints(run_id)",
    "create index if not exists idx_pipeline_sink_checkpoints_run on pipeline_sink_checkpoints(run_id)",
)


MIGRATIONS = (
    Migration("20260714_postgresql_baseline_and_llm_cache", _BASELINE_STATEMENTS),
    Migration("20260716_m3_incremental_sync_state", _INCREMENTAL_SYNC_STATEMENTS),
    Migration("20260716_publish_manifest_release_jobs", _PUBLISHING_RUNTIME_STATEMENTS),
    Migration("20260723_m3_identity_signature", _M3_IDENTITY_STATEMENTS),
    Migration("20260724_onn_run_publish_input_snapshot", _ONN_RUN_CONTEXT_STATEMENTS),
    Migration("20260729_manual_export_jobs", _MANUAL_EXPORT_JOB_STATEMENTS),
    Migration("20260730_streaming_publication_pipeline", _STREAMING_PIPELINE_STATEMENTS),
    Migration("20260730_pipeline_sink_checkpoints", _PIPELINE_SINK_CHECKPOINT_STATEMENTS),
    Migration("20260730_filesystem_mql_exports", _FILESYSTEM_EXPORT_STATEMENTS),
    Migration("20260730_publication_plan_contract", _PUBLICATION_PLAN_CONTRACT_STATEMENTS),
    Migration("20260731_publication_plan_identity", _PUBLICATION_PLAN_IDENTITY_STATEMENTS),
    Migration("20260731_llm_structuring_canonical_output", _LLM_STRUCTURING_CANONICAL_OUTPUT_STATEMENTS),
    Migration("20260804_sync_event_outbox_leases", _SYNC_EVENT_OUTBOX_LEASE_STATEMENTS),
    Migration("20260804_manual_export_leases", _MANUAL_EXPORT_LEASE_STATEMENTS),
    Migration("20260804_pipeline_relation_quality", _PIPELINE_RELATION_QUALITY_STATEMENTS),
    Migration(
        "20260805_drop_redundant_pipeline_relation_index",
        _DROP_REDUNDANT_PIPELINE_RELATION_INDEX_STATEMENTS,
    ),
    Migration(
        "20260830_pipeline_sink_checkpoint_outcomes",
        _PIPELINE_SINK_CHECKPOINT_OUTCOMES_STATEMENTS,
    ),
    Migration(
        "20260903_pipeline_checkpoint_row_cursor",
        _PIPELINE_CHECKPOINT_ROW_CURSOR_STATEMENTS,
    ),
    Migration(
        "20260826_pipeline_object_row_state",
        _PIPELINE_OBJECT_ROW_STATE_STATEMENTS,
    ),
    Migration(
        "20260903_pipeline_objects_endpoint_index",
        _PIPELINE_OBJECTS_ENDPOINT_INDEX_STATEMENTS,
    ),
    Migration(
        "20260903_pipeline_relation_row_state",
        _PIPELINE_RELATION_ROW_STATE_STATEMENTS,
    ),
    Migration(
        "20260904_drop_pipeline_sink_checkpoint_outcomes",
        _DROP_PIPELINE_SINK_CHECKPOINT_OUTCOMES_STATEMENTS,
    ),
    Migration(
        "20260908_mql_import_records",
        _MQL_IMPORT_STATEMENTS,
    ),
    Migration(
        "20260920_drop_m3_sync_state_tables",
        _DROP_M3_SYNC_STATE_STATEMENTS,
    ),
    Migration(
        "20260921_sync_event_outbox_dead_letter",
        _SYNC_EVENT_OUTBOX_DEAD_LETTER_STATEMENTS,
    ),
    Migration(
        "20261024_pipeline_cleanup_indexes",
        _PIPELINE_CLEANUP_INDEX_STATEMENTS,
    ),
    Migration("20261028_execution_runtime", (
        """create table if not exists sync_fact_snapshots (
            id bigserial primary key, project_id bigint not null, checksum text not null,
            bundle jsonb not null, impact jsonb not null, created_at timestamptz not null default now(),
            unique(project_id,checksum))""",
        """create table if not exists onn_execution_jobs (
            run_id bigint primary key references onn_sync_runs(id),
            project_id bigint not null, status text not null default 'queued',
            payload jsonb not null, snapshot jsonb not null,
            lease_owner text, lease_until timestamptz, attempt integer not null default 0,
            created_at timestamptz not null default now())""",
        "create index if not exists idx_onn_execution_jobs_claim on onn_execution_jobs(status,lease_until)",
        """create table if not exists execution_assets (
            project_id bigint not null, id text not null, kind text not null, name text not null,
            status text not null, payload jsonb not null, error_message text,
            created_at timestamptz not null default now(), primary key(project_id,id))""",
        """create table if not exists execution_tasks (
            id text primary key, project_id bigint not null, asset_id text not null, kind text not null,
            status text not null default 'queued', payload jsonb not null, result jsonb not null default '{}',
            lease_owner text, lease_until timestamptz, error_message text,
            created_at timestamptz not null default now(), updated_at timestamptz not null default now(),
            foreign key(project_id,asset_id) references execution_assets(project_id,id))""",
        "create index if not exists idx_execution_tasks_claim on execution_tasks(status,created_at)",
        """create table if not exists execution_workers (
            worker_id text primary key, capabilities jsonb not null, heartbeat_at timestamptz not null)""",
    )),
    Migration("20261028_reference_rechecks", (
        """create table reference_scopes (
            scope_key text primary key, project_id bigint not null, target_id bigint not null,
            namespace text not null, plan jsonb not null, created_at timestamptz not null default now())""",
        """create table pending_references (
            id bigserial primary key, scope_key text not null references reference_scopes(scope_key),
            scan_id text not null, row_key text not null, row_index bigint not null,
            relationship_key text not null, source_row jsonb not null,
            last_run_id text not null, status text not null default 'pending',
            attempts integer not null default 0, lease_owner text, lease_until timestamptz,
            next_check_at timestamptz not null default now(), error_message text,
            created_at timestamptz not null default now(), updated_at timestamptz not null default now(),
            unique(scope_key,scan_id,row_key,relationship_key))""",
        "create index idx_pending_references_due on pending_references(status,next_check_at,id)",
        "create index idx_reference_scopes_project on reference_scopes(project_id,target_id)",
    )),
    Migration("20261028_stream_watermark", (
        # 每个源批后按更新时间刷新增对象；缺少该索引会反复扫描已同步的所有对象。
        "create index idx_pipeline_objects_watermark on pipeline_objects(run_id,status,updated_at,class_name,object_id)",
    )),
    Migration("20261102_execution_lifecycle", (
        # 内容版本去重与当前版本指针分开；恢复旧内容时不能继续使用最近创建的版本。
        """create table sync_fact_heads (
            project_id bigint primary key, checksum text not null, revision bigint not null default 1,
            impact jsonb not null default '{}', updated_at timestamptz not null default now(),
            foreign key(project_id,checksum) references sync_fact_snapshots(project_id,checksum))""",
        """insert into sync_fact_heads(project_id,checksum,impact)
            select distinct on (s.project_id) s.project_id,s.checksum,s.impact
            from sync_fact_snapshots s left join plugin_contexts p on p.project_id=s.project_id
            order by s.project_id,
                ((s.bundle->'context'->'resources')=(p.context_payload::jsonb->'resources')) desc nulls last,
                s.created_at desc,s.id desc""",
        """create table execution_task_children (
            task_id text not null references execution_tasks(id), node_id text not null,
            run_id bigint not null references onn_sync_runs(id),
            primary key(task_id,node_id), unique(run_id))""",
        """insert into execution_task_children(task_id,node_id,run_id)
            select t.id,n.key,r.id from execution_tasks t
            cross join lateral jsonb_each(case when jsonb_typeof(t.result->'nodes')='object'
                then t.result->'nodes' else '{}'::jsonb end) n
            join onn_sync_runs r on r.id::text=n.value->>'run_id' and r.project_id=t.project_id
            on conflict do nothing""",
    )),
    Migration("20261103_execution_schedules", (
        # 流程定时计划：调度器只创建普通 dag 任务，保持与手动运行同一执行/血缘契约。
        """create table if not exists execution_schedules (
            id text primary key, project_id bigint not null, asset_id text not null,
            name text not null, interval_seconds integer not null,
            enabled boolean not null default true, next_run_at timestamptz not null,
            last_run_id text, last_error text,
            created_at timestamptz not null default now(), updated_at timestamptz not null default now(),
            foreign key(project_id,asset_id) references execution_assets(project_id,id))""",
        "create index if not exists idx_execution_schedules_due on execution_schedules(enabled,next_run_at)",
        "create index if not exists idx_execution_schedules_project on execution_schedules(project_id,created_at desc)",
    )),
    Migration("20261111_relation_fanout_quality", (
        "alter table pipeline_relation_quality add column if not exists fanout_limit_exceeded_count bigint not null default 0",
    )),
    Migration("20261111_sink_commit_counts", (
        "alter table pipeline_sink_checkpoints add column if not exists succeeded_rows bigint not null default 0",
        "alter table pipeline_sink_checkpoints add column if not exists failed_rows bigint not null default 0",
        "alter table pipeline_sink_checkpoints add column if not exists accounting_contract text not null default 'legacy-processed/v1'",
    )),
    Migration(_checkpoint_outbox.VERSION, _checkpoint_outbox.STATEMENTS),
    Migration(_target_index.VERSION, _target_index.STATEMENTS),
    Migration("20261125_target_structure_migrations", (
        """create table if not exists target_structure_migrations (
            id serial primary key,
            project_id bigint not null,
            target_id bigint not null,
            target_key text not null,
            schema_name text not null,
            applied jsonb not null,
            backup jsonb not null,
            status text not null default 'applied',
            error_message text,
            created_at text not null)""",
        "create index if not exists idx_target_structure_migrations_target "
        "on target_structure_migrations(project_id,target_id,created_at desc)",
    )),
    Migration("20261126_target_structure_migration_status", (
        # 已部署过 20261125 的库不会重跑那个版本，列变更必须单独一个版本。
        "alter table target_structure_migrations add column if not exists status text not null default 'applied'",
        "alter table target_structure_migrations add column if not exists error_message text",
    )),
    Migration("20261128_preflight_profiles", _target_profiles),
    Migration("20261201_identity_conflict_details", ("""
        create table pipeline_conflict_details (
          run_id text not null references pipeline_runs(run_id) on delete cascade,
          class_name text not null, object_id text not null, table_name text not null,
          conflict_fields jsonb not null, first_row_index bigint not null, last_row_index bigint not null,
          primary key(run_id, class_name, object_id)
        )""",)),
)

MIGRATIONS += (Migration("20261203_relation_target_baselines", ("""
    create table pipeline_relation_target_baselines (
      project_id bigint not null,
      target_key text not null,
      namespace text not null,
      relationship_key text not null,
      identity_hash text not null,
      edge_name text not null,
      from_class text not null,
      to_class text not null,
      from_id text not null,
      to_id text not null,
      datasource_id bigint not null,
      table_name text not null,
      row_index bigint not null,
      primary key(project_id,target_key,namespace,relationship_key,identity_hash)
    )""",)),)

MIGRATIONS += (Migration('20261203_relation_target_pending', (
    'alter table pipeline_relation_target_baselines add column pending boolean not null default false',
    'create index ix_relation_target_pending on pipeline_relation_target_baselines (project_id,target_key,namespace,relationship_key,identity_hash) where pending',
)),)

MIGRATIONS += (Migration("20261204_pipeline_completion_receipt", (
    "alter table pipeline_runs add column completion_receipt jsonb",
)),)

MIGRATIONS += (Migration("20261204_target_source_baselines", ("""
    create table target_source_baselines (
        project_id bigint not null, namespace_id bigint not null,
        target_id bigint not null references publish_targets(id) on delete cascade,
        scan_id text not null, output_key text not null, datasource_id bigint not null, table_name text not null,
        destination text not null, signature text not null, task_id bigint not null, updated_at timestamptz not null default now(),
        revision bigint, pending_before bigint,
        primary key (project_id, namespace_id, target_id, scan_id, output_key)
    )""",)),)

MIGRATIONS += (Migration("20261204_llm_semantic_cache_lookup", (
    "create index idx_cache_semantic_input on llm_structuring_cache_entries "
    "(project_id,dataset_key,rule_fingerprint,input_fingerprint,compatibility_version)",
)),)

MIGRATIONS += (Migration("20261205_closed_record_receipts", ("""
    create table pipeline_closed_receipts (
      run_id text not null references pipeline_runs(run_id) on delete cascade,
      target_key text not null, kind text not null, name text not null, identity text not null,
      succeeded boolean not null, primary key(run_id,target_key,kind,name,identity)
    )""",
    "create index if not exists idx_pipeline_relations_closed_from on pipeline_relations(run_id,from_class,from_id,relationship_key)",
    "create index if not exists idx_pipeline_relations_closed_to on pipeline_relations(run_id,to_class,to_id,relationship_key)",
)),)

MIGRATIONS += (Migration("20261205_optional_object_absence", ("""
    create table pipeline_object_absences(run_id text not null references pipeline_runs(run_id) on delete cascade,
       scan_id text not null,class_name text not null, rows bigint not null, primary key(run_id,scan_id,class_name))""",)),)

MIGRATIONS += (Migration("20261205_identity_destination_bindings", ("""
    create table identity_destination_bindings (
        location text primary key, project_id bigint not null, generation text not null,
        owned_names jsonb not null, first_batch_id bigint not null,
        updated_at timestamptz not null default now()
    )""",)),)

MIGRATIONS += (Migration("20261205_target_namespace_uniqueness", (
    "alter table namespaces drop constraint if exists namespaces_project_id_name_key",
    "create unique index namespaces_project_target_name on namespaces(project_id,name,coalesce(target_id,0))",
)),)

MIGRATIONS += (Migration("20261205_destination_identity_namespace", (
    "alter table identity_destination_bindings add column identity_namespace text",
)),)

MIGRATIONS += (Migration("20261205_target_projection_invalidations", ("""
    create table target_projection_invalidations (
        destination_key text not null, member text not null, receipt_boundary bigint not null,
        invalidated_at timestamptz not null default now(), primary key(destination_key,member)
    )""",)),)

MIGRATIONS += (Migration("20261225_lineage_refresh_state", ("""
    create table if not exists sync_fact_refresh_states (
        project_id bigint primary key,
        source_fingerprint text not null,
        status text not null,
        attempts integer not null default 0,
        next_attempt_at bigint,
        last_attempt_at bigint not null,
        last_success_at bigint,
        error_code text,
        error_status integer,
        error_message text,
        error_detail jsonb,
        updated_at timestamptz not null default now()
    )""",
    "create index if not exists idx_sync_fact_refresh_due on sync_fact_refresh_states(status,next_attempt_at)",
)),)
CURRENT_MIGRATION_VERSION = MIGRATIONS[-1].version

EXPECTED_TABLE_COLUMNS = {
    "target_projection_invalidations": frozenset("destination_key member receipt_boundary invalidated_at".split()),
    "sync_fact_refresh_states": frozenset("project_id source_fingerprint status attempts next_attempt_at last_attempt_at last_success_at error_code error_status error_message error_detail updated_at".split()),
    "identity_destination_bindings": frozenset("location project_id generation identity_namespace owned_names first_batch_id updated_at".split()),
    "pipeline_object_absences": frozenset("run_id scan_id class_name rows".split()),
    "pipeline_closed_receipts": frozenset('run_id target_key kind name identity succeeded'.split()),
    "target_source_baselines": frozenset("project_id namespace_id target_id scan_id output_key datasource_id table_name destination signature task_id updated_at revision pending_before".split()),
    "pipeline_relation_target_baselines": frozenset(
        "project_id target_key namespace relationship_key identity_hash edge_name from_class to_class from_id to_id datasource_id table_name row_index pending".split()
    ),
    "pipeline_conflict_details": frozenset("run_id class_name object_id table_name conflict_fields first_row_index last_row_index".split()),
    "target_preflight_reports": frozenset("project_id target_id scope_key report checked_at".split()),
    "target_table_profiles": frozenset("project_id target_id scope_key table_name has_object_id status lease available_at result measured_at error_code".split()),
    "execution_schedules": frozenset("id project_id asset_id name interval_seconds enabled next_run_at last_run_id last_error created_at updated_at".split()),
    "sync_fact_heads": frozenset("project_id checksum revision impact updated_at".split()),
    "execution_task_children": frozenset("task_id node_id run_id".split()),
    "reference_scopes": frozenset("scope_key project_id target_id namespace plan created_at".split()),
    "pending_references": frozenset("id scope_key scan_id row_key row_index relationship_key source_row last_run_id status attempts lease_owner lease_until next_check_at error_message created_at updated_at".split()),
    "sync_fact_snapshots": frozenset("id project_id checksum bundle impact created_at".split()),
    "execution_assets": frozenset("project_id id kind name status payload error_message created_at".split()),
    "execution_tasks": frozenset("id project_id asset_id kind status payload result lease_owner lease_until error_message created_at updated_at".split()),
    "execution_workers": frozenset("worker_id capabilities heartbeat_at".split()),
    "onn_execution_jobs": frozenset("run_id project_id status payload snapshot lease_owner lease_until attempt created_at".split()),
    "schema_migrations": frozenset("version applied_at".split()),
    "publish_targets": frozenset("id project_id target_key name target_type endpoint auth_type auth_config config is_primary is_active last_test_status created_at updated_at".split()),
    "release_batches": frozenset("id project_id batch_code name source_type scope_type scope_config target_summary status progress_percent namespace_id namespace_name plan_id plan_checksum error_message started_at completed_at created_at updated_at".split()),
    "release_logs": frozenset("id batch_id task_id level message payload created_at".split()),
    "release_tasks": frozenset("id batch_id target_id task_code task_type status step_index step_total progress_percent runtime_summary error_message started_at completed_at created_at updated_at".split()),
    "release_artifacts": frozenset("id batch_id artifact_type artifact_key artifact_version content artifact_metadata created_at".split()),
    "release_results": frozenset("id batch_id task_id target_id success summary warning_summary error_summary verification_summary result_uri created_at".split()),
    "release_jobs": frozenset("id project_id batch_id status payload attempt_count max_attempts available_at lease_owner lease_until error_message started_at completed_at created_at updated_at".split()),
    "sync_event_outbox": frozenset("id project_id release_batch_id event_type sequence_no payload published_at claim_token claim_until created_at attempt_count last_error dead_lettered_at".split()),
    "class_progress": frozenset("id release_batch_id release_task_id class_name class_label class_type total_rows processed_rows failed_rows status error_message created_at updated_at".split()),
    "sync_rules": frozenset("id rule_id target scenario rule_payload is_active created_at updated_at".split()),
    "plugin_contexts": frozenset("project_id source context_payload created_at updated_at".split()),
    "namespaces": frozenset("id project_id name display_name description target_id is_default is_active config created_at updated_at".split()),
    "manual_export_records": frozenset("id project_id namespace namespace_id status progress_percent request_payload error_detail error_message lease_owner lease_until started_at completed_at created_at updated_at".split()),
    "manual_export_artifacts": frozenset("id record_id artifact_key artifact_type label filename storage_path content_type metadata byte_size created_at".split()),
    "remote_operations": frozenset("id operation_code project_id namespace_id namespace_name target_id operation_type operation_name target_kind target_name risk_level status preview_content_type preview_filename preview_text preview_payload summary result_payload error_message created_at started_at completed_at".split()),
    "onn_sync_runs": frozenset("id project_id run_code run_mode status progress_percent selected_steps namespace_id target_id summary error_message created_at started_at completed_at updated_at".split()),
    "onn_sync_run_steps": frozenset("id run_id project_id step_key label status progress_percent step_index summary result_payload error_message started_at completed_at created_at updated_at".split()),
    "llm_structuring_cache_entries": frozenset("id project_id datasource_id dataset_key record_key_hash rule_fingerprint input_fingerprint compatibility_version status output_values evidence model_audit usage_payload validation_payload lease_owner lease_until hit_count last_hit_at created_at updated_at".split()),
    "llm_structuring_cache_runs": frozenset("id batch_id project_id rule_fingerprint cache_hits cache_misses generated_rows failed_rows saved_llm_calls summary created_at updated_at".split()),
    "pipeline_runs": frozenset("run_id project_id release_batch_id plan_id plan_checksum status created_at updated_at completion_receipt".split()),
    "pipeline_checkpoints": frozenset("run_id scan_id last_row_index last_row_key processed_rows status updated_at".split()),
    "pipeline_objects": frozenset("run_id class_name object_id values status conflict_fields datasource_id table_name first_row_index last_row_index row_state created_at updated_at".split()),
    "pipeline_relations": frozenset("run_id relationship_key identity_hash edge_name from_class to_class from_id to_id datasource_id table_name row_index row_state created_at".split()),
    "pipeline_failures": frozenset("id run_id scan_id row_index code message mapping_definition_id details created_at".split()),
    "pipeline_sink_checkpoints": frozenset("run_id target_key record_kind last_key processed_rows succeeded_rows failed_rows accounting_contract status updated_at".split()),
    "pipeline_relation_quality": frozenset("run_id relationship_key datasource_id table_name driver_row_count blank_join_count unmatched_join_count endpoint_id_failure_count fanout_limit_exceeded_count materialized_relation_count excluded_object_reference_count required scan_scope created_at updated_at".split()),
    "mql_import_records": frozenset("id project_id target_id status progress_percent mql_text statements_json last_success_index result_json error_message lease_owner lease_until started_at completed_at created_at updated_at".split()),
}


EXPECTED_TABLE_COLUMNS['target_structure_migrations'] = frozenset(
    "id project_id target_id target_key schema_name applied backup status error_message created_at".split())

EXPECTED_NULLABLE_COLUMNS = {
    "identity_destination_bindings": frozenset({"identity_namespace"}),
    "sync_fact_refresh_states": frozenset("next_attempt_at last_success_at error_code error_status error_message error_detail".split()),
    "target_table_profiles": frozenset("lease result measured_at error_code".split()),
    "target_structure_migrations": frozenset("error_message".split()),
    "execution_schedules": frozenset("last_run_id last_error".split()),
    "pending_references": frozenset("lease_owner lease_until error_message".split()),
    "onn_execution_jobs": frozenset("lease_owner lease_until".split()),
    "execution_assets": frozenset("error_message".split()),
    "execution_tasks": frozenset("lease_owner lease_until error_message".split()),
    "publish_targets": frozenset("last_test_status".split()),
    "release_batches": frozenset("namespace_id namespace_name plan_id plan_checksum error_message started_at completed_at".split()),
    "release_logs": frozenset("task_id payload".split()),
    "release_tasks": frozenset("target_id error_message started_at completed_at".split()),
    "release_results": frozenset("task_id target_id result_uri".split()),
    "release_jobs": frozenset("lease_owner lease_until error_message started_at completed_at".split()),
    "sync_event_outbox": frozenset("release_batch_id published_at claim_token claim_until last_error dead_lettered_at".split()),
    "class_progress": frozenset("release_task_id class_label error_message".split()),
    "namespaces": frozenset("display_name description target_id".split()),
    "manual_export_records": frozenset("namespace_id error_message lease_owner lease_until started_at completed_at".split()),
    "remote_operations": frozenset("namespace_id namespace_name target_id target_kind target_name preview_content_type preview_filename preview_text error_message started_at completed_at".split()),
    "onn_sync_runs": frozenset("namespace_id target_id error_message started_at completed_at".split()),
    "onn_sync_run_steps": frozenset("error_message started_at completed_at".split()),
    "llm_structuring_cache_entries": frozenset("datasource_id lease_owner lease_until last_hit_at".split()),
    "llm_structuring_cache_runs": frozenset("batch_id rule_fingerprint".split()),
    "pipeline_runs": frozenset("release_batch_id completion_receipt".split()),
    "target_source_baselines": frozenset("revision pending_before".split()),
    "pipeline_checkpoints": frozenset("last_row_key".split()),
    "pipeline_failures": frozenset("mapping_definition_id".split()),
    "mql_import_records": frozenset("target_id error_message lease_owner lease_until started_at completed_at".split()),
}


EXPECTED_INDEX_COLUMNS = {
    "idx_execution_schedules_due": ("execution_schedules", ("enabled", "next_run_at")),
    "idx_execution_schedules_project": ("execution_schedules", ("project_id", "created_at")),
    "idx_pipeline_objects_watermark": ("pipeline_objects", ("run_id", "status", "updated_at", "class_name", "object_id")),
    "idx_publish_targets_project": ("publish_targets", ("project_id", "is_active")),
    "idx_release_batches_project": ("release_batches", ("project_id", "id")),
    "idx_release_tasks_batch": ("release_tasks", ("batch_id", "id")),
    "idx_release_logs_batch": ("release_logs", ("batch_id", "id")),
    "idx_release_artifacts_batch": ("release_artifacts", ("batch_id", "id")),
    "idx_release_jobs_claim": ("release_jobs", ("status", "available_at", "lease_until", "id")),
    "idx_sync_event_outbox_pending": ("sync_event_outbox", ("published_at", "id")),
    "idx_sync_event_outbox_claim": ("sync_event_outbox", ("published_at", "claim_until", "id")),
    "idx_sync_event_outbox_dead_letter": ("sync_event_outbox", ("event_type", "dead_lettered_at", "id")),
    "idx_manual_export_records_project": ("manual_export_records", ("project_id", "id")),
    "idx_manual_export_records_claim": ("manual_export_records", ("status", "id")),
    "idx_manual_export_records_lease": ("manual_export_records", ("status", "lease_until", "id")),
    "idx_cache_lookup": ("llm_structuring_cache_entries", ("project_id", "dataset_key", "rule_fingerprint", "record_key_hash")),
    "idx_cache_semantic_input": ("llm_structuring_cache_entries", ("project_id", "dataset_key", "rule_fingerprint", "input_fingerprint", "compatibility_version")),
    "idx_cache_status_lease": ("llm_structuring_cache_entries", ("status", "lease_until")),
    "idx_pipeline_objects_stream": ("pipeline_objects", ("run_id", "status", "class_name", "object_id")),
    "idx_pipeline_runs_cleanup": ("pipeline_runs", ("updated_at", "run_id")),
    "idx_pipeline_checkpoints_run": ("pipeline_checkpoints", ("run_id",)),
    "idx_pipeline_failures_run": ("pipeline_failures", ("run_id", "id")),
    "idx_pipeline_relation_quality_run": ("pipeline_relation_quality", ("run_id", "relationship_key")),
    "idx_mql_import_records_project": ("mql_import_records", ("project_id", "id")),
    "idx_mql_import_records_claim": ("mql_import_records", ("status", "id")),
    "idx_mql_import_records_lease": ("mql_import_records", ("status", "lease_until", "id")),
}
EXPECTED_TABLE_COLUMNS['api_checkpoint_outbox'] = _checkpoint_outbox.TABLE_COLUMNS
EXPECTED_NULLABLE_COLUMNS['api_checkpoint_outbox'] = _checkpoint_outbox.NULLABLE_COLUMNS
EXPECTED_INDEX_COLUMNS.update(_checkpoint_outbox.INDEX_COLUMNS)
EXPECTED_TABLE_COLUMNS.update(_target_index.TABLE_COLUMNS)
EXPECTED_NULLABLE_COLUMNS.update(_target_index.NULLABLE_COLUMNS)
EXPECTED_INDEX_COLUMNS.update(_target_index.INDEX_COLUMNS)
