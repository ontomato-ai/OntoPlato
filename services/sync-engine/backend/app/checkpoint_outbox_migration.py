"""API checkpoint 回调的持久 intent；由 migrations 统一注册，禁止运行时建表。"""
VERSION = "20261114_api_checkpoint_outbox"
STATEMENTS = ("""
create table api_checkpoint_outbox (
 intent_key text primary key,
 project_id bigint not null,
 batch_id bigint not null unique references release_batches(id) on delete cascade,
 payload text not null,
 payload_hash text not null,
 target_evidence text not null,
 status text not null default 'pending',
 attempt_count integer not null default 0,
 available_at timestamptz not null default now(),
 lease_token text,
 lease_until timestamptz,
 last_error text,
 receipt text,
 created_at timestamptz not null default now(),
 updated_at timestamptz not null default now()
)
""", "create index idx_api_checkpoint_outbox_claim on api_checkpoint_outbox(status, available_at, lease_until)")
TABLE_COLUMNS = frozenset("intent_key project_id batch_id payload payload_hash target_evidence status attempt_count available_at lease_token lease_until last_error receipt created_at updated_at".split())
NULLABLE_COLUMNS = frozenset("lease_token lease_until last_error receipt".split())
INDEX_COLUMNS = {"idx_api_checkpoint_outbox_claim": ("api_checkpoint_outbox", ("status", "available_at", "lease_until"))}
