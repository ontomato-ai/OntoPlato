"""Ordered, request-local candidate lookup. Large indexes use a private temporary file."""
from collections import defaultdict
from contextlib import closing
from heapq import merge
import json
import sqlite3


class RelationIndexStorageError(OSError):
    code = "relation_index_storage_exhausted"


class CandidateIndex:
    def __init__(self, *, max_rows, max_bytes, encode, decode):
        self.max_rows, self.max_bytes = max_rows, max_bytes
        self.encode, self.decode = encode, decode
        self.rows = []
        self.positions = defaultdict(list)
        self.byte_count = 0
        self.count = 0
        self.db = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.db is not None:
            self.db.close()  # SQLite unlinks the private file on close.
            self.db = None
        self.rows.clear()
        self.positions.clear()

    def _store(self, number, keys, row):
        data = json.dumps(self.encode(row), ensure_ascii=False, separators=(",", ":"))
        self.db.execute("INSERT INTO payloads VALUES (?, ?)", (number, data))
        self.db.executemany("INSERT INTO postings VALUES (?, ?)", ((key, number) for key in keys))

    @staticmethod
    def _check_storage(exc):
        if getattr(exc, "sqlite_errorcode", 0) == sqlite3.SQLITE_FULL:
            raise RelationIndexStorageError("关系计算临时磁盘空间不足，释放空间后可从已完成的检查点继续") from exc
        raise exc

    def add(self, keys, row, size):
        keys = frozenset(keys)
        if not keys:
            return
        self.byte_count += size + sum(len(key.encode("utf-8")) + 64 for key in keys)
        try:
            if self.db is None and (self.count >= self.max_rows or self.byte_count > self.max_bytes):
                self.db = sqlite3.connect("")
                self.db.execute("PRAGMA cache_size=-1024")
                self.db.execute("PRAGMA journal_mode=OFF")  # disposable scratch, no recovery on reuse
                self.db.execute("CREATE TABLE payloads (position INTEGER PRIMARY KEY, data TEXT NOT NULL)")
                self.db.execute("CREATE TABLE postings (key TEXT, position INTEGER, PRIMARY KEY(key,position)) WITHOUT ROWID")
                for number, (old_keys, old_row) in enumerate(self.rows):
                    self._store(number, old_keys, old_row)
                self.rows.clear()
                self.positions.clear()
            if self.db is None:
                self.rows.append((keys, row))
                for key in keys:
                    self.positions[key].append(self.count)
            else:
                self._store(self.count, keys, row)
            self.count += 1
        except sqlite3.Error as exc:
            self._check_storage(exc)

    def finish(self):
        if self.db is not None:
            try:
                self.db.commit()
            except sqlite3.Error as exc:
                self._check_storage(exc)

    def find(self, keys):
        keys = frozenset(keys)
        if not keys:
            return
        if self.db is None:
            previous = -1
            for number in merge(*(self.positions.get(key, ()) for key in keys)):
                if number != previous:
                    yield self.rows[number][1]
                    previous = number
            return
        # An exact key walks the ordered B-tree directly. Multi-value bindings
        # union row positions before decoding, preserving distinct physical rows.
        if len(keys) == 1:
            query = "SELECT position FROM postings WHERE key=? ORDER BY position"
            argument = next(iter(keys))
        else:
            query = """SELECT DISTINCT position FROM postings
                       WHERE key IN (SELECT value FROM json_each(?)) ORDER BY position"""
            argument = json.dumps(list(keys), ensure_ascii=False)
        try:
            with closing(self.db.execute(query, (argument,))) as positions, closing(self.db.cursor()) as payloads:
                for (number,) in positions:
                    data, = payloads.execute("SELECT data FROM payloads WHERE position=?", (number,)).fetchone()
                    value, types = json.loads(data)
                    yield self.decode(value, types)
        except sqlite3.Error as exc:
            self._check_storage(exc)
