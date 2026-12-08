from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Callable, ContextManager


COMPATIBILITY_VERSION = "llm-structuring-v5"


def canonical_fingerprint(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def record_identity_hash(record: dict[str, Any], row_index: int) -> str:
    source_table = str(record.get("_source_table") or "").strip().casefold()
    source_record_id = record.get("source_record_id")
    source_row_index = record.get("_source_row_index")
    if source_record_id not in (None, ""):
        identity = {
            "key": "source_record_id",
            "source_table": source_table or None,
            "value": source_record_id,
        }
    elif source_row_index not in (None, ""):
        try:
            normalized_source_row_index: int | str = int(source_row_index)
        except (TypeError, ValueError):
            normalized_source_row_index = str(source_row_index)
        identity = {
            "key": "source_row_index",
            "source_table": source_table or None,
            "value": normalized_source_row_index,
        }
    else:
        identity = None
    for key in ("id", "record_id", "_id"):
        if identity is not None:
            break
        if record.get(key) not in (None, ""):
            identity = {"key": key, "value": record.get(key)}
            break
    if identity is None:
        identity = {"key": "row_index", "value": int(row_index)}
    return canonical_fingerprint(identity)


@dataclass(frozen=True)
class LLMStructuringCacheKey:
    project_id: int
    datasource_id: int | None
    dataset_key: str
    record_key_hash: str
    rule_fingerprint: str
    input_fingerprint: str
    compatibility_version: str = COMPATIBILITY_VERSION

    @classmethod
    def build(
        cls,
        *,
        project_id: int,
        datasource_id: int | None,
        dataset_key: str,
        record: dict[str, Any],
        row_index: int,
        rule: dict[str, Any],
        input_payload: dict[str, Any],
        runtime_fingerprint: Any = None,
        compatibility_version: str = COMPATIBILITY_VERSION,
    ) -> "LLMStructuringCacheKey":
        rule_payload: Any = rule
        if runtime_fingerprint not in (None, "", {}, []):
            # Keep model/Prompt runtime identity in the existing rule hash so
            # the persisted schema remains compatible while changed runtime
            # assets cannot reuse an older inference.
            rule_payload = {
                "rule": rule,
                "runtime_fingerprint": runtime_fingerprint,
            }
        return cls(
            project_id=int(project_id),
            datasource_id=int(datasource_id) if datasource_id is not None else None,
            dataset_key=str(dataset_key or "unknown"),
            record_key_hash=record_identity_hash(record, row_index),
            rule_fingerprint=canonical_fingerprint(rule_payload),
            input_fingerprint=canonical_fingerprint(input_payload),
            compatibility_version=compatibility_version,
        )

    def params(self) -> tuple[Any, ...]:
        return (
            self.project_id,
            self.dataset_key,
            self.record_key_hash,
            self.rule_fingerprint,
            self.input_fingerprint,
            self.compatibility_version,
        )


@dataclass
class CacheClaim:
    state: str
    entry_id: int | None = None
    generated: dict[str, Any] = field(default_factory=dict)
    validation: dict[str, Any] = field(default_factory=dict)


class LLMStructuringCacheRepository:
    def __init__(self, connection_factory: Callable[[], ContextManager[Any]]):
        self._connection_factory = connection_factory

    @staticmethod
    def _where() -> str:
        return """
            project_id=? and dataset_key=? and record_key_hash=?
            and rule_fingerprint=? and input_fingerprint=? and compatibility_version=?
        """

    @staticmethod
    def _semantic_where() -> str:
        return """
            project_id=? and dataset_key=? and rule_fingerprint=?
            and input_fingerprint=? and compatibility_version=?
        """

    @staticmethod
    def _semantic_params(key: LLMStructuringCacheKey) -> tuple[Any, ...]:
        return (
            key.project_id,
            key.dataset_key,
            key.rule_fingerprint,
            key.input_fingerprint,
            key.compatibility_version,
        )

    @staticmethod
    def _hit(conn: Any, row: Any) -> CacheClaim:
        conn.execute(
            """
            update llm_structuring_cache_entries
            set hit_count=hit_count+1, last_hit_at=now(), updated_at=now()
            where id=?
            """,
            (row["id"],),
        )
        generated = {
            "value": dict(row.get("output_values") or {}),
            "evidence": dict(row.get("evidence") or {}),
            "model_audit": dict(row.get("model_audit") or {}),
            "usage": dict(row.get("usage_payload") or {}),
        }
        return CacheClaim(
            state="hit",
            entry_id=int(row["id"]),
            generated=generated,
            validation=dict(row.get("validation_payload") or {}),
        )

    def claim(
        self,
        key: LLMStructuringCacheKey,
        *,
        owner: str,
        force_refresh: bool = False,
    ) -> CacheClaim:
        with self._connection_factory() as conn:
            params = self._semantic_params(key)
            lookup = f"""
                select * from llm_structuring_cache_entries
                where {self._semantic_where()}
                  and (status='success' or (status='pending' and lease_until > now()))
                order by case when status='success' then 0 else 1 end, updated_at desc, id desc
                limit 1
            """
            if not force_refresh:
                cached = conn.execute(lookup, params).fetchone()
                if cached:
                    if cached["status"] == "success":
                        return self._hit(conn, cached)
                    return CacheClaim(state="busy", entry_id=int(cached["id"]))
            # Distinct source identities can request the same inference. The row
            # unique key alone cannot serialize their simultaneous cache misses.
            conn.execute("select pg_advisory_xact_lock(hashtextextended(?, 0))",
                         (canonical_fingerprint(params),))
            semantic_row = conn.execute(lookup, params).fetchone()
            if semantic_row and semantic_row["status"] == "pending":
                return CacheClaim(state="busy", entry_id=int(semantic_row["id"]))
            if semantic_row and not force_refresh:
                return self._hit(conn, semantic_row)
            if force_refresh:
                conn.execute(f"delete from llm_structuring_cache_entries where {self._semantic_where()}", params)
            inserted = conn.execute(
                """
                insert into llm_structuring_cache_entries
                (project_id,datasource_id,dataset_key,record_key_hash,rule_fingerprint,input_fingerprint,
                 compatibility_version,status,lease_owner,lease_until)
                values (?,?,?,?,?,?,?,'pending',?,now() + interval '5 minutes')
                on conflict (project_id,dataset_key,record_key_hash,rule_fingerprint,input_fingerprint,compatibility_version)
                do nothing
                returning id
                """,
                (
                    key.project_id,
                    key.datasource_id,
                    key.dataset_key,
                    key.record_key_hash,
                    key.rule_fingerprint,
                    key.input_fingerprint,
                    key.compatibility_version,
                    owner,
                ),
            ).fetchone()
            if inserted:
                return CacheClaim(state="claimed", entry_id=int(inserted["id"]))

            row = conn.execute(
                f"select * from llm_structuring_cache_entries where {self._where()}",
                key.params(),
            ).fetchone()
            if row and row["status"] == "success":
                return self._hit(conn, row)

            takeover = conn.execute(
                """
                update llm_structuring_cache_entries
                set lease_owner=?, lease_until=now() + interval '5 minutes', updated_at=now()
                where id=? and status='pending' and (lease_until is null or lease_until < now())
                returning id
                """,
                (owner, row["id"] if row else 0),
            ).fetchone()
            if takeover:
                return CacheClaim(state="claimed", entry_id=int(takeover["id"]))
            return CacheClaim(state="busy", entry_id=int(row["id"]) if row else None)

    def save_success(
        self,
        key: LLMStructuringCacheKey,
        *,
        owner: str,
        generated: dict[str, Any],
        validation: dict[str, Any],
    ) -> None:
        raw_values = generated.get("value") or generated.get("values") or generated.get("output") or {}
        validated_values = validation.get("values") if isinstance(validation, dict) else None
        values = validated_values if isinstance(validated_values, dict) else raw_values
        with self._connection_factory() as conn:
            cursor = conn.execute(
                f"""
                update llm_structuring_cache_entries
                set status='success', output_values=?::jsonb, evidence=?::jsonb,
                    model_audit=?::jsonb, usage_payload=?::jsonb, validation_payload=?::jsonb,
                    lease_owner=null, lease_until=null, updated_at=now()
                where {self._where()} and status='pending' and lease_owner=?
                """,
                (
                    json.dumps(values, ensure_ascii=False, default=str),
                    json.dumps(generated.get("evidence") or {}, ensure_ascii=False, default=str),
                    json.dumps(generated.get("model_audit") or {}, ensure_ascii=False, default=str),
                    json.dumps(generated.get("usage") or {}, ensure_ascii=False, default=str),
                    json.dumps(validation or {}, ensure_ascii=False, default=str),
                    *key.params(),
                    owner,
                ),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("LLM 结构化缓存写入失败：缓存占用已失效")

    def renew_claim(self, key: LLMStructuringCacheKey, *, owner: str) -> None:
        with self._connection_factory() as conn:
            conn.execute(
                f"update llm_structuring_cache_entries set lease_until=now() + interval '5 minutes' "
                f"where {self._where()} and status='pending' and lease_owner=?",
                (*key.params(), owner),
            )

    def release_claim(self, key: LLMStructuringCacheKey, *, owner: str) -> None:
        with self._connection_factory() as conn:
            conn.execute(
                f"delete from llm_structuring_cache_entries where {self._where()} and status='pending' and lease_owner=?",
                (*key.params(), owner),
            )

    def save_run_summary(
        self,
        *,
        batch_id: int | None,
        project_id: int,
        summary: dict[str, Any],
        rule_fingerprint: str | None = None,
    ) -> None:
        payload = dict(summary or {})
        with self._connection_factory() as conn:
            conn.execute(
                """
                insert into llm_structuring_cache_runs
                (batch_id,project_id,rule_fingerprint,cache_hits,cache_misses,
                 generated_rows,failed_rows,saved_llm_calls,summary)
                values (?,?,?,?,?,?,?,?,?::jsonb)
                """,
                (
                    int(batch_id) if batch_id is not None else None,
                    int(project_id),
                    str(rule_fingerprint) if rule_fingerprint else None,
                    int(payload.get("cache_hits") or 0),
                    int(payload.get("cache_misses") or 0),
                    int(payload.get("generated_rows") or 0),
                    int(payload.get("failed_rows") or 0),
                    int(payload.get("saved_llm_calls") or 0),
                    json.dumps(payload, ensure_ascii=False, default=str),
                ),
            )


__all__ = [
    "COMPATIBILITY_VERSION",
    "CacheClaim",
    "LLMStructuringCacheKey",
    "LLMStructuringCacheRepository",
    "canonical_fingerprint",
    "record_identity_hash",
]
