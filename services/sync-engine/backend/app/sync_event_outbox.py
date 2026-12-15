from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable
from uuid import uuid4


_CLAIM_LEASE_SECONDS = 60

logger = logging.getLogger(__name__)


class SyncEventOutboxPublisher:
    def __init__(self, connection_factory: Callable):
        self.connection_factory = connection_factory

    async def publish_once(
        self,
        sender: Callable[[dict[str, Any]], Awaitable[None]],
        *,
        limit: int = 100,
        event_type: str | None = None,
        exclude_event_type: str | None = None,
        is_permanent_error: Callable[[BaseException], bool] | None = None,
    ) -> int:
        claim_token = uuid4().hex
        now = datetime.now(timezone.utc)
        claim_until = now + timedelta(seconds=_CLAIM_LEASE_SECONDS)
        # 死信事件不再参与 claim：永久性失败（如目标端 4xx 拒绝）重试多少次都不会成功，
        # 留在队列里只会形成毒消息，把 worker 的配额全部吃掉。
        filters = ["published_at is null", "dead_lettered_at is null", "(claim_until is null or claim_until < ?)"]
        params: list[Any] = [now.isoformat()]
        if event_type is not None:
            filters.append("event_type=?")
            params.append(event_type)
        if exclude_event_type is not None:
            filters.append("event_type<>?")
            params.append(exclude_event_type)
        where_clause = " and ".join(filters)
        with self.connection_factory() as conn:
            rows = conn.execute(
                f"""
                with candidates as (
                    select id
                    from sync_event_outbox
                    where {where_clause}
                    order by id asc
                    for update skip locked
                    limit ?
                )
                update sync_event_outbox event
                set claim_token=?, claim_until=?
                from candidates
                where event.id=candidates.id
                returning event.*
                """,
                (
                    *params,
                    max(1, int(limit)),
                    claim_token,
                    claim_until.isoformat(),
                ),
            ).fetchall()
        published = 0
        for row in rows:
            event = dict(row)
            payload = event.get("payload")
            if isinstance(payload, str):
                try:
                    event["payload"] = json.loads(payload)
                except json.JSONDecodeError:
                    event["payload"] = {}
            try:
                await sender(event)
            except Exception as exc:
                permanent = bool(is_permanent_error and is_permanent_error(exc))
                with self.connection_factory() as conn:
                    conn.execute(
                        """
                        update sync_event_outbox
                        set attempt_count=attempt_count+1,
                            last_error=?,
                            claim_token=null,
                            claim_until=null,
                            dead_lettered_at=case when ? then ? else dead_lettered_at end
                        where id=? and published_at is null and claim_token=?
                        """,
                        (
                            f"{type(exc).__name__}: {exc}"[:2000],
                            permanent,
                            datetime.now(timezone.utc).isoformat(),
                            event["id"],
                            claim_token,
                        ),
                    )
                if permanent:
                    logger.warning(
                        "事件 %s（%s）被目标端永久拒绝，已进死信不再重试：%s",
                        event["id"],
                        event.get("event_type"),
                        f"{type(exc).__name__}: {exc}"[:500],
                    )
                continue
            with self.connection_factory() as conn:
                updated = conn.execute(
                    """
                    update sync_event_outbox
                    set published_at=?, claim_token=null, claim_until=null
                    where id=? and published_at is null and claim_token=?
                    """,
                    (datetime.now(timezone.utc).isoformat(), event["id"], claim_token),
                )
            published += int(updated.rowcount > 0)
        return published
