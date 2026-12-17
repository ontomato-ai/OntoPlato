"""Durable enqueue for source-change release acknowledgements.

The ack is written into the shared ``sync_event_outbox`` table with its own
``event_type`` and delivered by ``source_change_release_ack_worker``. Unlike
the release lifecycle path, this enqueue uses a short-lived autocommit
connection so it can run while the release finalization transaction still
holds its own lock, and it never leaks a pooled connection into the caller's
event loop.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row


ACK_EVENT_TYPE = "source_change_release_ack"


def enqueue_source_change_release_ack(
    database_url: str,
    schema: str,
    *,
    project_id: int,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Insert one ack event with an isolated, immediately committed connection."""

    with psycopg.connect(str(database_url), row_factory=dict_row, autocommit=True) as conn:
        conn.execute(
            sql.SQL("set search_path to {}, public").format(sql.Identifier(str(schema)))
        )
        cursor = conn.execute(
            """
            insert into sync_event_outbox
            (project_id,release_batch_id,event_type,sequence_no,payload,created_at)
            values (%s,%s,%s,%s,%s::jsonb,%s)
            returning id
            """,
            (
                int(project_id),
                None,
                ACK_EVENT_TYPE,
                0,
                json.dumps(payload or {}, ensure_ascii=False),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        inserted_id = int(cursor.fetchone()["id"])
    return {"id": inserted_id}


__all__ = ["ACK_EVENT_TYPE", "enqueue_source_change_release_ack"]
