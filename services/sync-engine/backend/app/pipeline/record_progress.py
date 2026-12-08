"""Per-object and per-relation publication progress."""

import sqlite3
from collections import Counter
from typing import Any


class RecordProgress:
    def __init__(self, rows: list[dict[str, Any]], *, resumed: bool, streaming_objects: bool,
                 durable: bool, tracks_source: bool = True):
        self.rows = {"object": {}, "relation": {}}
        self.attempts = {"object": Counter(), "relation": Counter()}
        self.failures = {"object": Counter(), "relation": Counter()}
        self.unknown_writer = {"object": resumed, "relation": resumed}
        self.unknown_source = resumed or not tracks_source
        self.durable = durable
        self.finalized = False
        self.reading = set()
        self.active = None
        self.released_batch = 0
        self.wait_reasons = {}
        self.stream_receipts = None
        for item in rows:
            kind, key = item["class_type"], item["class_name"]
            self.rows[kind][key] = {
                "key": key,
                "label": item.get("relationship_label") or item.get("class_label") or key,
                "processed": None if self.unknown_source else 0,
                "total": None,
            }

    def add_staged(self, counts: dict[str, dict[str, int]] | None) -> None:
        if self.unknown_source or not counts:
            return
        for kind, values in counts.items():
            for key, count in values.items():
                if key in self.rows[kind]:
                    self.rows[kind][key]["processed"] += count

    def seal(self, class_progress: list[dict[str, Any]]) -> None:
        totals = {(row["class_type"], row["class_name"]): int(row["total_rows"]) for row in class_progress}
        for kind, rows in self.rows.items():
            for key, row in rows.items():
                row["total"] = totals.get((kind, key), 0)
                if row["processed"] is None:
                    row["processed"] = row["total"]
                else:
                    # 封账后的持久化计数才是本次可写集合。批次累加会把随后被
                    # 端点校验/质量过滤掉的身份也算进来，出现过「已处理 39,600
                    # / 总数 39,200」这种自相矛盾的数字。
                    row["processed"] = min(row["processed"], row["total"])

    def add_receipt(self, kind: str, batch: list[dict[str, Any]], failures: Counter) -> None:
        key_field = "class_name" if kind == "object" else "relationship_key"
        self.attempts[kind].update(str(item[key_field]) for item in batch)
        self.failures[kind].update(failures)

    def add_stream_receipt(self, batch, failed_ids):
        """Count latest acknowledged outcomes per identity. Temporary disk storage bounds RAM."""
        if not batch:
            return
        if self.stream_receipts is None:
            self.stream_receipts = sqlite3.connect("")  # private, automatically unlinked on close
            self.stream_receipts.execute("create table receipts (name text, id text, failed integer, primary key(name,id)) without rowid")
        db = self.stream_receipts
        name = batch[0]["class_name"]  # writer batches contain exactly one class
        for failed in (False, True):
            keys = [(name, item["object_id"]) for item in batch if (item["object_id"] in failed_ids) == failed]
            if not keys:
                continue
            changed = db.total_changes
            db.executemany("insert or ignore into receipts values (?, ?, ?)" , ((n, i, failed) for n, i in keys))
            inserted = db.total_changes - changed
            self.attempts["object"][name] += inserted
            if failed:
                self.failures["object"][name] += inserted
            if inserted < len(keys) and (failed or self.failures["object"][name]):
                changed = db.total_changes
                db.executemany("update receipts set failed=? where name=? and id=? and failed<>?",
                               ((failed, n, i, failed) for n, i in keys))
                self.failures["object"][name] += (1 if failed else -1) * (db.total_changes - changed)

    def close(self):
        if self.stream_receipts is not None:
            self.stream_receipts.close()

    def settle(self, class_progress: list[dict[str, Any]]) -> None:
        """Finish the transaction without manufacturing per-class write receipts."""
        self.seal(class_progress)
        self.finalized = True

    def snapshot(self) -> dict[str, list[dict[str, Any]]]:
        result = {}
        for kind, rows in self.rows.items():
            unknown = self.unknown_writer[kind]
            result[kind + "s"] = []
            for key, row in rows.items():
                attempted = self.attempts[kind][key]
                failed = self.failures[kind][key]
                total = row["total"]
                settled = total is not None and attempted >= total and not unknown
                status = "queued"
                if settled:
                    status = "completed" if self.durable or self.finalized else "awaiting_commit"
                elif self.finalized:
                    status = "unverified" if unknown or attempted else "unwritten"
                elif self.active == (kind, key):
                    status = "writing"
                elif kind == "object" and key in self.reading:
                    status = "preparing"
                elif attempted:
                    status = "awaiting_source" if total is None else "queued"
                elif row["processed"]:
                    status = "staged"
                confirmed = min(attempted, total) if total is not None else attempted
                synced = max(0, confirmed - failed) if self.durable or self.finalized else 0
                result[kind + "s"].append({
                    "status": status,
                    **row,
                    "synced": synced,
                    "released": (self.released_batch if self.active == (kind, key) else 0) if not self.finalized else 0,
                    **({"wait_reason": self.wait_reasons[(kind, key)]} if not self.finalized and total is None
                       and status != "writing" and (kind, key) in self.wait_reasons else {}),
                    "failed": failed,
                    **({"receipt_note": "续跑前未保存逐类回执，计数仅含本次确认的写入"} if unknown else {}),
                    "remaining": None if unknown or total is None else max(0, total - attempted),
                })
        return result
