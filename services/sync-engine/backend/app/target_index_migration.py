"""目标索引维护队列与所有权登记，由 migrations 统一注册。"""

VERSION = "20261125_target_index_maintenance"
STATEMENTS = (
    """
    create table target_index_jobs (
        project_id bigint not null,
        target text not null,
        generation bigint not null default 1 check (generation > 0),
        source_run_id text collate "C" not null,
        source_run_created_at timestamptz not null,
        payload jsonb not null,
        status text not null default 'pending'
            check (status in ('pending','running','retry','failed','completed')),
        attempt_count integer not null default 0 check (attempt_count >= 0),
        max_attempts integer not null check (max_attempts > 0 and attempt_count <= max_attempts),
        available_at timestamptz not null default clock_timestamp(),
        lease_token text,
        lease_until timestamptz,
        last_error text,
        result jsonb,
        created_at timestamptz not null default clock_timestamp(),
        updated_at timestamptz not null default clock_timestamp(),
        primary key (project_id,target),
        check (case when status='running' then lease_token is not null and lease_until is not null
                    else lease_token is null and lease_until is null end)
    )
    """,
    "create index idx_target_index_jobs_claim on target_index_jobs(status,available_at,lease_until)",
    """
    create table target_index_manifest (
        physical_scope text not null,
        index_name text not null,
        project_id bigint not null,
        target text not null,
        definition jsonb not null,
        state text not null default 'intent' check (state in ('intent','owned')),
        updated_at timestamptz not null default clock_timestamp(),
        primary key (physical_scope,index_name)
    )
    """,
    "create index idx_target_index_manifest_owner on target_index_manifest(project_id,target,physical_scope)",
    """
    create table target_index_discovery (
        result_id bigint primary key references release_results(id) on delete cascade,
        discovered_at timestamptz not null default clock_timestamp()
    )
    """,
    """
    create index idx_release_results_index_intents on release_results(id)
    where success=1 and strpos(summary,'"index_maintenance_intent"') > 0
    """,
)
TABLE_COLUMNS = {
    "target_index_jobs": frozenset(
        "project_id target generation source_run_id source_run_created_at payload status attempt_count "
        "max_attempts available_at lease_token lease_until last_error result created_at updated_at".split()
    ),
    "target_index_manifest": frozenset(
        "physical_scope index_name project_id target definition state updated_at".split()
    ),
    "target_index_discovery": frozenset("result_id discovered_at".split()),
}
NULLABLE_COLUMNS = {"target_index_jobs": frozenset("lease_token lease_until last_error result".split())}
INDEX_COLUMNS = {
    "idx_target_index_jobs_claim": ("target_index_jobs", ("status", "available_at", "lease_until")),
    "idx_target_index_manifest_owner": ("target_index_manifest", ("project_id", "target", "physical_scope")),
    "idx_release_results_index_intents": ("release_results", ("id",)),
}
