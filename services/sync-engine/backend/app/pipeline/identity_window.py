"""Bounded read-ahead of one cursor. Only a complete cursor can seal unordered identities."""
import asyncio
from collections import deque
from contextlib import aclosing
import json
import sqlite3
from time import monotonic
from .platform_object_id import _atom
from app.sources.wire_values import encode_wire_value, decode_wire_value


class IdentityWindow:
    max_batch_wait = 5.0

    def __init__(self, identities, *, byte_limit=64 * 1024 * 1024, batch_bytes=8 * 1024 * 1024):
        self.identities = identities
        self.byte_limit = byte_limit
        self.batch_bytes = batch_bytes
        self.db = sqlite3.connect("")
        self.db.executescript("""
            pragma temp_store=file;
            create table horizon(name text,id text,last_row integer,anchor text,source_bytes integer,primary key(name,id)) without rowid;
            create table groups_seen(anchor text primary key, seen integer, expected integer) without rowid;
            create index horizon_row on horizon(name,last_row,id);

        """)
        self.complete = False
        self._sequence = 0
        self._waiting_since = {}

    @property
    def rows_read(self):
        return self._sequence

    def next_flush_delay(self):
        if self._waiting_since:
            return max(0.0, self.max_batch_wait + min(self._waiting_since.values()) - monotonic())
        return None

    def closed(self, through, size):
        if not self.complete and not self.db.execute("select 1 from groups_seen limit 1").fetchone():
            return
        condition = "" if self.complete else """and exists (select 1 from groups_seen g
            where g.anchor=h.anchor and g.seen=g.expected)"""
        for name in self.identities.names:
            if not self.complete and name not in self.identities.anchored_classes:
                continue
            # Retain the tail for the next page, so a wide source producing many
            # classes cannot turn DM array DML into one commit per class per row.
            while candidates := self.db.execute(f"""select name,id,source_bytes from horizon h where name=? and last_row<=?
                    {condition} order by last_row,id limit ?""", (name, through, size)).fetchall():
                batch, bytes_seen = [], 0
                for entity, identity, source_bytes in candidates:
                    batch.append((entity, identity))
                    bytes_seen += source_bytes
                    if bytes_seen >= self.batch_bytes:
                        break
                if len(batch) < size and bytes_seen < self.batch_bytes:
                    # Sparse classes should still make progress while a slow driver is open.
                    since = self._waiting_since.setdefault(name, monotonic())
                    if monotonic() - since < self.max_batch_wait:
                        break
                self._waiting_since.pop(name, None)
                self.db.executemany("delete from horizon where name=? and id=?", batch)
                yield batch
            else:
                self._waiting_since.pop(name, None)

    async def rows(self, source):
        # Only compact identity evidence spills to disk. Bounded pages are volatile;
        # the PostgreSQL staging transaction owns the durable scan checkpoint.
        changed, space = asyncio.Event(), asyncio.Event()
        queue = deque()
        outstanding = 0
        done = False

        async def produce():
            nonlocal outstanding, done
            page, size = [], 0

            def store_page():
                nonlocal outstanding
                payload = b'[' + b','.join(page) + b']'
                queue.append(payload)
                outstanding += len(payload)
                changed.set()

            try:
                async with aclosing(source):
                    async for row in source:
                        # v2 file cursors sort by row_key, not the physical row_index.
                        self._sequence += 1
                        idx = self._sequence
                        row = {**row, "_window_sequence": idx}
                        data = row["data"]
                        atom = _atom(data.get(self.identities.anchor))
                        anchor = json.dumps(atom, ensure_ascii=False) if atom is not None else None
                        count = row.get("identity_group_count")
                        if (self.identities.anchor == "__datagov_row_key" and row.get("row_version") is not None
                                and row.get("row_key") == data.get(self.identities.anchor)):
                            count = 1  # Managed v2 view guarantees unique row_key in this table.
                        # Platform text identities retain exact bytes. A case-insensitive DB
                        # group can overcount an exact value, which simply defers its closure.
                        if isinstance(anchor, str) and isinstance(count, int) and count > 0:
                            self.db.execute("""insert into groups_seen values(?,1,?) on conflict(anchor)
                                do update set seen=seen+1, expected=max(expected,excluded.expected)""", (anchor, count))
                        else:
                            anchor = None
                        encoded = json.dumps(encode_wire_value(row), separators=(',', ':'), ensure_ascii=False).encode()
                        self.db.executemany("""insert into horizon values(?,?,?,?,?) on conflict(name,id)
                            do update set last_row=max(last_row,excluded.last_row)""",
                            ((name, oid, idx, anchor if name in self.identities.anchored_classes else None, len(encoded))
                             for name, oid in self.identities(data)))
                        page.append(encoded)
                        size += len(encoded)
                        if len(page) >= 128 or size >= 1024 * 1024 or row.get("page_end"):
                            store_page()
                            page, size = [], 0
                            if outstanding >= self.byte_limit:
                                while outstanding > self.byte_limit // 2:
                                    space.clear()
                                    await space.wait()
                            await asyncio.sleep(0)
                    if page:
                        store_page()
                self.complete = True
            finally:
                done = True
                changed.set()

        producer = asyncio.create_task(produce())
        try:
            while queue or not done:
                if not queue:
                    changed.clear()
                    await changed.wait()
                    continue
                payload = queue.popleft()
                outstanding -= len(payload)
                space.set()
                for value, types in json.loads(payload):
                    yield decode_wire_value(value, types)
            await producer
        finally:
            producer.cancel()
            await asyncio.gather(producer, return_exceptions=True)

    def close(self):
        self.db.close()
