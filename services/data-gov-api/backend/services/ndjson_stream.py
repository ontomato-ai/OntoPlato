"""Encode complete UTF-8 NDJSON lines into bounded HTTP response chunks."""
import json


async def ndjson_chunks(records, chunk_bytes=64 * 1024):
    buffer = bytearray()
    async for record in records:
        buffer.extend(json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        buffer.append(10)
        if len(buffer) >= chunk_bytes or record.get("record_type") == "manifest":
            yield bytes(buffer)
            buffer.clear()
    if buffer:
        yield bytes(buffer)
