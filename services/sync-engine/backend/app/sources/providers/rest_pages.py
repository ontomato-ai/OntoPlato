"""Page negotiation and completeness checks, independent of HTTP/authentication."""
from dataclasses import dataclass
from contextlib import ExitStack
import hashlib
import heapq
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from app.sources.http_security import ResponseSizeLimitExceeded


@dataclass
class RestPage:
    rows: list
    number: int
    start: int
    size: int
    total: int | None


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                                     default=str).encode()).hexdigest()


class OrderedPages:
    """External merge for unordered change feeds. A reader owns at most 16 input files."""

    def __init__(self):
        self.directory = TemporaryDirectory(prefix="api-change-pages-")
        self.runs = []
        self.sequence = 0

    def _path(self):
        self.sequence += 1
        return Path(self.directory.name) / str(self.sequence)

    def add(self, records):
        if records:
            path = self._path()
            with path.open("w", encoding="utf-8") as out:
                for item in sorted(records, key=lambda x: x[:3]):
                    out.write(json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n")
            self.runs.append(path)

    def _merge(self, paths):
        with ExitStack() as stack:
            streams = [map(json.loads, stack.enter_context(p.open(encoding="utf-8"))) for p in paths]
            yield from heapq.merge(*streams, key=lambda x: x[:3])

    def __iter__(self):
        while len(self.runs) > 16:
            next_runs = []
            for i in range(0, len(self.runs), 16):
                group = self.runs[i:i+16]
                path = self._path()
                with path.open("w", encoding="utf-8") as out:
                    for item in self._merge(group):
                        out.write(json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n")
                for old in group:
                    old.unlink()
                next_runs.append(path)
            self.runs = next_runs
        yield from self._merge(self.runs)

    def close(self):
        self.directory.cleanup()


class ProviderReadError(ValueError):
    """A business error returned by an upstream collection API."""


class PageContractError(ValueError):
    """The response did not demonstrate the proposed pagination strategy."""


def _tail_record(fetch, lookup, path, mode, size, total):
    # Some providers limit pageIndex independently of offset or ignore a requested size of one.
    # Verify using the negotiated page size if the compact probe is unsupported.
    try:
        result = fetch(total if mode == "page" else 1, total - 1, 1, None)
        rows = lookup(result, path)
        if isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict):
            return rows[0]
    except ProviderReadError:
        pass
    while True:
        number = (total - 1) // size + 1
        offset = (number - 1) * size
        try:
            rows = lookup(fetch(number, offset, size, None), path)
        except ResponseSizeLimitExceeded:
            if size == 1:
                raise
            size = max(1, size // 2)
            continue
        except ProviderReadError as exc:
            raise ProviderReadError(
                f"API 全量读取预检失败：上游拒绝末页（第 {number} 页，每页 {size} 行）：{exc}。"
                "本次未确认完整范围。请核对接口提供方声明的稳定排序或分页能力后重新派发。"
            ) from exc
        index = total - 1 - offset
        if isinstance(rows, list) and len(rows) > index and isinstance(rows[index], dict):
            return rows[index]
        raise PageContractError("API 末页与来源声明的总数不一致，无法确认读取范围")


def pages(fetch, *, mode, size, lookup, record_path, pagination, identity, order, verify, limit,
          resume=None, progress=None):
    """Never advance an ordinal until the response has been checked. A size change preserves the offset."""
    start = int(resume["position"]) if resume else 0
    size = int(resume["size"]) if resume else size
    total = resume.get("total") if resume else None
    end_identity = resume.get("end_identity") if resume else None
    end_fingerprint = None
    cursor = None
    requests = 0
    empty_pages = 0
    next_page, skip = divmod(start, size)
    next_page += 1
    variable_pages = False
    visited_tokens = set()
    boundaries = set()
    previous_id = None
    first = True
    missing = object()
    if mode == "cursor" and verify and not pagination.get("next_cursor_path"):
        raise ValueError("API 游标分页契约缺少下一页游标路径，无法验证读取是否完整")
    while True:
        number = next_page if mode == "page" else requests + 1
        if mode != "page":
            skip = 0
        requests += 1
        if (requests > limit and total is None) or empty_pages >= limit:
            raise ValueError("API 来源未提供可验证的结束位置，分页请求数已达上限")
        try:
            payload = fetch(number, start, size, cursor)
        except ResponseSizeLimitExceeded as exc:
            if mode not in {"page", "offset"}:
                raise ResponseSizeLimitExceeded(f"pagination mode {mode!r} cannot safely reduce page_size") from exc
            if size == 1:
                raise ResponseSizeLimitExceeded("API source response exceeds limit even at minimum page_size=1") from exc
            if mode == "page" and variable_pages:
                raise ResponseSizeLimitExceeded("API 的页长不固定，改变页大小无法保留已读位置。请使用游标或固定页长重新派发。") from exc
            size = max(1, size // 2)
            if progress:
                progress(start, total, number, f"上游单页响应过大，已自动调整为每页 {size} 行")
            next_page, skip = divmod(start, size)
            next_page += 1
            continue
        except ProviderReadError as exc:
            raise ProviderReadError(f"API 来源读取失败，第 {number} 页，已读取 {start} 行：{exc}") from exc
        rows = lookup(payload, record_path)
        if not isinstance(rows, list):
            raise ValueError("generic REST API response record path must resolve to a list")
        observed = lookup(payload, pagination.get("total_path")) if pagination.get("total_path") else None
        more_path = pagination.get("has_more_path")
        more = lookup(payload, more_path) if more_path else None
        if observed is not None:
            try:
                observed = int(str(observed))
            except (TypeError, ValueError) as exc:
                raise ValueError("API 来源声明的记录总数不是整数，无法验证读取范围") from exc
            if observed < 0:
                raise ValueError("API returned a negative total")
            if total is None:
                total = observed
            elif observed != total and not (order and end_identity is not None and observed >= total):
                raise ValueError("API 来源总数在扫描期间发生变化，请按新的来源窗口重读")
        if first and not start and mode == "page" and (len(rows) > size or
                total is not None and 0 < len(rows) < min(size, total)):
            size = len(rows)  # server-side clamp; verify the first page using its effective size
            continue
        if first and verify and mode in {"page", "offset"} and total and total > size:
            if progress:
                progress(start, total, number, "验证末页")
            last = _tail_record(fetch, lookup, record_path, mode, size, total)
            if not order:
                end_fingerprint = fingerprint(last)
            if order:
                anchor = last.get(order["identity_field"])
                if anchor is None or (end_identity is not None and end_identity != anchor):
                    raise ValueError("API 末页记录已变化，无法恢复原读取范围")
                end_identity = anchor
                first_key = rows[0].get(order["identity_field"]) if rows and isinstance(rows[0], dict) else None
                if start + 1 < total and (first_key is None or type(anchor) != type(first_key) or anchor <= first_key):
                    raise PageContractError("API 首尾记录不符合声明的唯一标识顺序")
        first = False
        rows = rows[skip:]
        if total is not None and mode in {"page", "offset"}:
            remaining = max(0, total - start)
            if len(rows) > remaining and not (order and end_identity is not None and observed is not None and observed > total):
                raise ValueError("API 返回的数据超出声明总数，无法确认读取范围")
            rows = rows[:remaining]
            if start < total and (not rows or mode == "page" and len(rows) < min(size - skip, total - start)):
                raise ValueError(f"API 漏页：已读取 {start} 行，来源声明 {total} 行")
        if mode in {"page", "offset"}:
            end = start + len(rows)
            if more is True and (not rows or total is not None and end >= total and observed == total):
                raise ValueError("API 声明还有下一页，但返回的行数与分页位置不符")
            if more is False and total is not None and end < total:
                raise ValueError("API 在到达声明总数之前已返回结束标记")
        if not all(isinstance(row, dict) for row in rows):
            raise ValueError("generic REST API response records must be objects")
        if order and rows:
            for row in rows:
                key = row.get(order["identity_field"])
                if not isinstance(key, (str, int, float)) or key == "" or (
                        previous_id is not None and (type(key) != type(previous_id) or key <= previous_id)):
                    raise PageContractError("来源未按已声明的唯一标识升序返回，无法安全翻页")
                previous_id = key
        if rows and not order and mode in {"page", "offset", "cursor"}:
            # Compare whole pages. Two feeds may legitimately share their boundary keys.
            signature = fingerprint(rows)
            if signature in boundaries:
                raise ValueError("API 重复返回已读取的页，请检查提供方的分页能力")
            boundaries.add(signature)
        empty_pages = 0 if rows else empty_pages + 1
        if mode == "cursor" and total is not None and start + len(rows) > total:
            raise ValueError("API 游标返回的行数超过声明总数，无法确认读取范围")
        if mode == "none" and (more is True or total is not None and len(rows) != total):
            raise ValueError("API 单次响应未覆盖声明的总数，缺少分页契约")
        end = start + len(rows)
        done = mode == "none"
        if mode == "cursor":
            path = pagination.get("next_cursor_path")
            token = lookup(payload, path, missing) if path else None
            if token is missing:
                if verify and (more is True or total is None and rows and more is not False):
                    raise PageContractError("API 响应缺少声明的下一页游标，无法确认是否已读完")
                token = None
            done = token is None or token is False or token == ""
            if done:
                if more is True or total is not None and end != total:
                    raise PageContractError("API 游标提前结束，来源记录不完整")
            else:
                marker = fingerprint(token)
                if marker in visited_tokens:
                    raise ValueError("generic REST API cursor pagination did not make progress")
                if more is False:
                    raise PageContractError("API 同时返回结束标记和下一页游标，无法确认读取范围")
                visited_tokens.add(marker)
                cursor = token
        elif total is not None and end >= total:
            done = True
            if (end_identity is not None and previous_id != end_identity
                    or end_fingerprint is not None and (not rows or fingerprint(rows[-1]) != end_fingerprint)):
                raise ValueError("API 读取末行与预检不一致，无法确认读取范围")
        if progress:
            progress(end, total, number, "读取来源")
        yield RestPage(rows, number, start, size, total), end_identity
        start = end
        if done:
            break
        if mode == "cursor":
            continue
        if more is False or not rows or total is None and not verify and more is not True and len(rows) + skip < size:
            break
        if mode == "page":
            variable_pages |= len(rows) + skip != size
            next_page += 1
            skip = 0
