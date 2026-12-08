"""源字段「内容已被他处承载」的**确定性证据**（2026-09-18）。

为什么需要：字段被忽略之后，复核者要能回答一个问题——**它有没有归宿**？
- 「关系承载字段 / 技术字段 / 身份字段」→ 归宿是关系或对象身份，理由本身就是结论；
- 「重复来源」→ 归宿是**另一处的同名列**，这必须用数据证明，不能靠理由文本里的措辞。

**为什么不去匹配理由文本**：理由由模型用自然语言写（"同源""重复来源""已在数据源 256 侧做
LLM 结构化抽取"…），措辞千变万化；靠关键词判断等于把平台绑死在几种说法上。这里只认**数据证据**：
同一项目里另一张表存在**同名（大小写不敏感）字段**，且取值与样本高度重合。

**为什么不做语义猜测**：跨源列名不同（`Dialogue` vs `对话正文`）、一列拆成多列、多列合成一列，
这些都要语义判断，确定性层不猜——只报它证得了的东西（同名 + 取值重合率），其余交给模型/用户。

通用性约束（用户口径：面对纷繁复杂的数据，别把东西写死）：
- 阈值/样本量/预算都可配，且**只报事实**（重合率、样本量、是否集合完全相同），不报"结论"；
- 超预算或读不到数据 → 返回空证据（**绝不给半个结论**）；
- 只读 + `statement_timeout`；候选表来自 `table_schemas`，不猜表名。
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

# 证据语义的唯一契约名（消费方按它判断是不是"内容已被他处承载"）
COVERAGE_EVIDENCE_KIND = "content_covered_elsewhere"

DEFAULT_SAMPLE_ROWS = 500
DEFAULT_MIN_OVERLAP = 0.95
DEFAULT_MIN_SAMPLE_ROWS = 5
DEFAULT_BUDGET_ROWS = 200_000
STATEMENT_TIMEOUT_MS = 15_000

EVIDENCE_MAX_AGE_SECONDS = 24 * 3600
_CACHE_TTL_SECONDS = 300.0
_CACHE_MAX_ENTRIES = 200
_EVIDENCE_CACHE: dict[tuple[Any, ...], tuple[float, list[dict[str, Any]]]] = {}


def clear_coverage_evidence_cache() -> None:
    """测试/维护用：清空证据缓存。"""

    _EVIDENCE_CACHE.clear()


async def _scoped_row_count(db: AsyncSession, *, datasource_id: int, table_name: str) -> int:
    from services.tools.adapters.data_quality import _ROW_STATE_NOT_DELETED

    row = (
        await db.execute(
            sa_text(
                "SELECT COUNT(*) FROM datasource_rows "
                f"WHERE datasource_id = :ds AND table_name = :tbl AND {_ROW_STATE_NOT_DELETED}"
            ),
            {"ds": int(datasource_id), "tbl": str(table_name)},
        )
    ).scalar()
    return int(row or 0)


def _json_text(field: str, *, qualifier: str = "") -> str:
    escaped = str(field or "").replace("'", "''")
    return f"{qualifier}row_data->>'{escaped}'"


async def _value_overlap(
    db: AsyncSession,
    *,
    source: tuple[int, str, str],
    covering: tuple[int, str, str],
    sample_rows: int,
) -> dict[str, Any] | None:
    """两个「数据源.表.字段」的取值样本重合度（bounded，只读）。"""

    from services.tools.adapters.data_quality import _ROW_STATE_NOT_DELETED

    src_ds, src_table, src_field = source
    cov_ds, cov_table, cov_field = covering
    non_blank_a = f"COALESCE(BTRIM({_json_text(src_field, qualifier='a.')}), '') <> ''"
    non_blank_b = f"COALESCE(BTRIM({_json_text(cov_field, qualifier='b.')}), '') <> ''"
    sql = sa_text(
        f"""
        WITH src AS (
            SELECT {_json_text(src_field)} AS v FROM datasource_rows a
            WHERE a.datasource_id = :src_ds AND a.table_name = :src_table
              AND {_ROW_STATE_NOT_DELETED.replace('row_state', 'a.row_state')} AND {non_blank_a}
            LIMIT :sample
        ), cov AS (
            SELECT {_json_text(cov_field)} AS v FROM datasource_rows b
            WHERE b.datasource_id = :cov_ds AND b.table_name = :cov_table
              AND {_ROW_STATE_NOT_DELETED.replace('row_state', 'b.row_state')} AND {non_blank_b}
            LIMIT :sample
        )
        SELECT (SELECT COUNT(*) FROM src) AS src_rows,
               (SELECT COUNT(*) FROM cov) AS cov_rows,
               (SELECT COUNT(*) FROM src WHERE v IN (SELECT v FROM cov)) AS matched,
               (SELECT COUNT(*) FROM cov WHERE v NOT IN (SELECT v FROM src)) AS cov_only,
               (SELECT COUNT(*) FROM src WHERE v NOT IN (SELECT v FROM cov)) AS src_only
        """
    )
    row = (
        await db.execute(
            sql,
            {
                "src_ds": int(src_ds),
                "src_table": str(src_table),
                "cov_ds": int(cov_ds),
                "cov_table": str(cov_table),
                "sample": int(sample_rows),
            },
        )
    ).first()
    if not row:
        return None
    src_rows, cov_rows, matched, cov_only, src_only = (int(value or 0) for value in row)
    if not src_rows or not cov_rows:
        return None
    return {
        "sample_rows": {
            "source": src_rows,
            "covering": cov_rows,
            "matched": matched,
            "source_only": src_only,
            "covering_only": cov_only,
        },
        "overlap_ratio": round(matched / src_rows, 4),
        # 集合完全相同（双向无差集）——注意这是**样本内**的事实，不外推成全表
        "sample_sets_identical": src_only == 0 and cov_only == 0,
    }


async def _candidate_covering_fields(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    table_name: str,
    field_name: str,
    budget_rows: int,
) -> list[tuple[int, str, str]]:
    """同项目里带**同名（大小写不敏感）字段**、且行数在预算内的其它表。"""

    rows = (
        await db.execute(
            sa_text(
                """
                SELECT s.data_source_id, s.table_name, c->>'name' AS field_name
                FROM table_schemas s
                JOIN data_sources ds ON ds.id = s.data_source_id
                CROSS JOIN LATERAL json_array_elements(s.columns::json) c
                WHERE ds.project_id = :project_id
                  AND lower(c->>'name') = lower(:field_name)
                  AND NOT (s.data_source_id = :datasource_id AND s.table_name = :table_name)
                  AND COALESCE(s.row_count, 0) <= :budget
                ORDER BY s.data_source_id, s.table_name
                """
            ),
            {
                "project_id": int(project_id),
                "field_name": str(field_name),
                "datasource_id": int(datasource_id),
                "table_name": str(table_name),
                "budget": int(budget_rows),
            },
        )
    ).all()
    return [
        (int(row[0]), str(row[1]), str(row[2]))
        for row in rows
        if row and row[0] is not None and str(row[1] or "").strip()
    ]


async def source_field_coverage_evidence(
    db: AsyncSession,
    *,
    project_id: int,
    source: Mapping[str, Any],
    sample_rows: int = DEFAULT_SAMPLE_ROWS,
    min_overlap: float = DEFAULT_MIN_OVERLAP,
    min_sample_rows: int = DEFAULT_MIN_SAMPLE_ROWS,
    budget_rows: int = DEFAULT_BUDGET_ROWS,
    max_candidates: int = 5,
) -> list[dict[str, Any]]:
    """这个源字段的取值是否**已被同项目的另一处同名列承载**（证据，不是结论）。

    返回 `[]` 表示"没有证据支持重复来源"——既可能是它真有归宿（关系/身份/技术字段），
    也可能是内容确实没别处承载，还可能是数据量超出预算：**消费方不得据此判定缺口**。
    """

    datasource_id = int(source.get("datasource_id") or 0)
    table_name = str(source.get("table_name") or "").strip()
    field_name = str(source.get("field_name") or "").strip()
    if not datasource_id or not table_name or not field_name:
        return []

    cache_key = (
        int(project_id),
        datasource_id,
        table_name,
        field_name,
        int(sample_rows),
        float(min_overlap),
        int(budget_rows),
    )
    cached = _EVIDENCE_CACHE.get(cache_key)
    now = time.monotonic()
    if cached and now - cached[0] < _CACHE_TTL_SECONDS:
        return [dict(item) for item in cached[1]]

    evidence: list[dict[str, Any]] = []
    try:
        await db.execute(
            sa_text("SELECT set_config('statement_timeout', :ms, true)"),
            {"ms": str(STATEMENT_TIMEOUT_MS)},
        )
        # 预算门：先看声明行数，超预算直接不给证据（不查、不猜）
        declared = (
            await db.execute(
                sa_text(
                    "SELECT COALESCE(row_count, 0) FROM table_schemas "
                    "WHERE data_source_id = :ds AND table_name = :tbl"
                ),
                {"ds": datasource_id, "tbl": table_name},
            )
        ).scalar()
        if int(declared or 0) > int(budget_rows):
            return []
        actual = await _scoped_row_count(db, datasource_id=datasource_id, table_name=table_name)
        if actual > int(budget_rows):
            return []
        for candidate in (
            await _candidate_covering_fields(
                db,
                project_id=int(project_id),
                datasource_id=datasource_id,
                table_name=table_name,
                field_name=field_name,
                budget_rows=int(budget_rows),
            )
        )[: max(1, int(max_candidates))]:
            overlap = await _value_overlap(
                db,
                source=(datasource_id, table_name, field_name),
                covering=candidate,
                sample_rows=int(sample_rows),
            )
            if not overlap:
                continue
            if overlap["sample_rows"]["source"] < int(min_sample_rows):
                continue
            if overlap["overlap_ratio"] < float(min_overlap):
                continue
            evidence.append({
                "kind": COVERAGE_EVIDENCE_KIND,
                "source": {
                    "datasource_id": datasource_id,
                    "table_name": table_name,
                    "field_name": field_name,
                },
                "covering": {
                    "datasource_id": candidate[0],
                    "table_name": candidate[1],
                    "field_name": candidate[2],
                },
                # 只报事实：同名、重合率、样本量、样本内是否集合完全相同
                "basis": "same_field_name_value_overlap",
                "overlap_ratio": overlap["overlap_ratio"],
                "sample_sets_identical": overlap["sample_sets_identical"],
                "sample_rows": overlap["sample_rows"],
                "bounded_sample_rows": int(sample_rows),
            })
    except Exception as exc:  # 读不到/超时 → 没有证据，绝不给半个结论
        logger.warning(
            "source field coverage evidence unavailable for %s.%s.%s: %s",
            datasource_id,
            table_name,
            field_name,
            exc,
        )
        return []

    if len(_EVIDENCE_CACHE) > _CACHE_MAX_ENTRIES:
        _EVIDENCE_CACHE.clear()
    _EVIDENCE_CACHE[cache_key] = (now, [dict(item) for item in evidence])
    return evidence


def stamp_coverage_evidence(evidence: Mapping[str, Any]) -> dict[str, Any]:
    """给证据打**行数签名 + 记录时间**，供写入落库、读取时廉价校验是否过期。

    签名只用**能免费拿到**的行数（`table_schemas.row_count` 与证据里的样本量）：读取时一次
    查询就能判断"数据量变了没"。它抓得住增删（行数变化），抓不住原地改值——所以另有 TTL
    兜底（`EVIDENCE_MAX_AGE_SECONDS`）到期重算。宁可重算，不给过期证据。
    """

    stamped = dict(evidence)
    samples = evidence.get("sample_rows") if isinstance(evidence.get("sample_rows"), Mapping) else {}
    stamped["signature"] = {
        "source": {
            "datasource_id": _as_int(_as_mapping(evidence.get("source")).get("datasource_id")),
            "table_name": str(_as_mapping(evidence.get("source")).get("table_name") or ""),
            "sample_rows": _as_int(samples.get("source")),
        },
        "covering": {
            "datasource_id": _as_int(_as_mapping(evidence.get("covering")).get("datasource_id")),
            "table_name": str(_as_mapping(evidence.get("covering")).get("table_name") or ""),
            "sample_rows": _as_int(samples.get("covering")),
        },
    }
    stamped["recorded_at"] = _utc_now_iso()
    return stamped


def _as_mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _utc_now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def _persisted_coverage_evidence(definition: Mapping[str, Any]) -> dict[str, Any] | None:
    """从 definition 的 evidence_refs 里取出本类证据（写入时落库的那份）。"""

    refs = definition.get("evidence_refs")
    for item in refs if isinstance(refs, list) else []:
        if isinstance(item, Mapping) and item.get("kind") == COVERAGE_EVIDENCE_KIND:
            return dict(item)
    return None


async def _declared_row_count(db: AsyncSession, *, datasource_id: int, table_name: str) -> int:
    row = (
        await db.execute(
            sa_text(
                "SELECT COALESCE(row_count, 0) FROM table_schemas "
                "WHERE data_source_id = :ds AND table_name = :tbl"
            ),
            {"ds": int(datasource_id), "tbl": str(table_name)},
        )
    ).scalar()
    return _as_int(row)


async def evidence_is_current(
    db: AsyncSession,
    *,
    evidence: Mapping[str, Any],
    ttl_seconds: float = EVIDENCE_MAX_AGE_SECONDS,
) -> bool:
    """落库的证据还成立吗？只看**廉价信号**：记录时间 + 两侧表当前声明行数。

    行数对不上、或没有任何签名/时间戳（旧格式）→ 视为过期，交给上层重算。
    """

    recorded_at = str(evidence.get("recorded_at") or "").strip()
    signature = evidence.get("signature") if isinstance(evidence.get("signature"), Mapping) else {}
    if not recorded_at or not signature:
        return False
    try:
        from datetime import datetime, timezone

        recorded = datetime.fromisoformat(recorded_at)
        if recorded.tzinfo is None:
            recorded = recorded.replace(tzinfo=timezone.utc)
        if (datetime.now(timezone.utc) - recorded).total_seconds() >= float(ttl_seconds):  # >= ：Windows 时钟分辨率粗，ttl=0 时用 > 可能算得 elapsed 恰为 0
            return False
    except Exception:
        return False
    for side in ("source", "covering"):
        entry = signature.get(side) if isinstance(signature.get(side), Mapping) else {}
        datasource_id = _as_int(entry.get("datasource_id"))
        table_name = str(entry.get("table_name") or "").strip()
        if not datasource_id or not table_name:
            return False
        current = await _declared_row_count(db, datasource_id=datasource_id, table_name=table_name)
        if current and current != _as_int(entry.get("sample_rows")):
            return False
    return True


def coverage_evidence_summary(evidence: Mapping[str, Any]) -> str:

    covering = evidence.get("covering") if isinstance(evidence.get("covering"), Mapping) else {}
    samples = evidence.get("sample_rows") if isinstance(evidence.get("sample_rows"), Mapping) else {}
    target = ".".join(
        str(covering.get(key) or "").strip()
        for key in ("datasource_id", "table_name", "field_name")
        if str(covering.get(key) or "").strip()
    )
    ratio = evidence.get("overlap_ratio")
    identical = bool(evidence.get("sample_sets_identical"))
    if identical:
        return f"内容已由 {target} 承载（样本 {samples.get('source', 0)} 行取值完全一致）"
    percent = round(float(ratio or 0) * 100, 1)
    return (
        f"内容与 {target} 高度重合（样本重合 {percent}%："
        f"{samples.get('matched', 0)}/{samples.get('source', 0)} 行）"
    )


__all__ = [
    "COVERAGE_EVIDENCE_KIND",
    "DEFAULT_BUDGET_ROWS",
    "DEFAULT_MIN_OVERLAP",
    "DEFAULT_MIN_SAMPLE_ROWS",
    "DEFAULT_SAMPLE_ROWS",
    "attach_coverage_evidence",
    "clear_coverage_evidence_cache",
    "coverage_evidence_summary",
    "source_field_coverage_evidence",
]


async def attach_coverage_evidence(
    db: AsyncSession,
    *,
    project_id: int,
    definitions: Sequence[Mapping[str, Any]],
    max_fields: int = 20,
    **options: Any,
) -> dict[str, int]:
    """只给**被忽略**的字段补「内容已被他处承载」的证据（就地写进 definition）。

    - 只处理 `status == "ignored"`（未解决字段是待办，不是处置）；
    - `max_fields` 限制单次计算量，避免工作台首屏被大量忽略字段拖慢；
    - 单字段失败/超时只是没有证据，不影响其它字段，也不改任何处置；
    - **优先复用写入时落库的证据**：`evidence_refs` 里已有本类证据且行数签名仍有效 → 直接用，
      不扫数据；签名过期或没有才重算（见 `evidence_is_current`）。
    """

    checked = 0
    reused = 0
    covered = 0
    for definition in definitions if isinstance(definitions, Sequence) else []:
        if not isinstance(definition, dict):
            continue
        if str(definition.get("status") or "").strip().lower() != "ignored":
            continue
        if definition.get("coverage_evidence"):
            continue
        plain_evidence = _persisted_coverage_evidence(definition)
        if plain_evidence:
            try:
                if await evidence_is_current(db, evidence=plain_evidence):
                    definition["coverage_evidence"] = plain_evidence
                    definition["coverage_evidence_summary"] = coverage_evidence_summary(plain_evidence)
                    reused += 1
                    covered += 1
                    continue
            except Exception:  # 校验失败按"没证据"处理，下面重算
                pass
        source = definition.get("source") if isinstance(definition.get("source"), Mapping) else {}
        if not source:
            continue
        if checked >= max(0, int(max_fields)):
            break
        checked += 1
        try:
            evidence = await source_field_coverage_evidence(
                db, project_id=int(project_id), source=source, **options
            )
        except Exception:  # 证据是增强信息，取不到就不给，绝不冒泡打断工作台
            continue
        if not evidence:
            continue
        stamped = stamp_coverage_evidence(evidence[0])
        definition["coverage_evidence"] = stamped
        definition["coverage_evidence_summary"] = coverage_evidence_summary(stamped)
        refs = definition.get("evidence_refs")
        refs = list(refs) if isinstance(refs, list) else []
        if not any(
            isinstance(item, Mapping) and item.get("kind") == COVERAGE_EVIDENCE_KIND
            and (item.get("covering") or {}) == stamped["covering"]
            for item in refs
        ):
            refs.append(stamped)
        definition["evidence_refs"] = refs
        covered += 1
    return {"checked": checked, "reused": reused, "covered": covered}

