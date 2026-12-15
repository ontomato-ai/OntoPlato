"""本体锁定与写门禁（口径：`docs/architecture/2026-10-01-本体锁定与写门禁口径.md`）。

- **有效锁 = 自身被锁 ∪ 任一祖先被锁**（业务域 → 对象 → 属性）；关系只按自身锁判定
  （锁定端点对象不连带锁关系本身，但"改端点身份规则"由对象侧门禁拦住）。
- 命中锁 → **整批拒绝**（`OntologyLockedError`），一次返回全部命中项，绝不写一半。
- **解锁只走 REST / UI**：Harness 侧不注册解锁工具，AI 无权解锁。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    OntologyAttribute,
    OntologyDomain,
    OntologyEntity,
    OntologyLock,
)

DOMAIN = "domain"
ENTITY = "entity"
ATTRIBUTE = "attribute"
RELATIONSHIP = "relationship"
TARGET_TYPES = (DOMAIN, ENTITY, ATTRIBUTE, RELATIONSHIP)

UNLOCK_HINT = "在本体模型树或关系图谱中取消锁定后重试（AI 无权解锁）。"


class OntologyLockedError(Exception):
    """命中本体锁定：整批拒绝，一次返回全部命中项。"""

    def __init__(self, locked_items: Sequence[Mapping[str, Any]]) -> None:
        self.locked_items = [dict(item) for item in locked_items]
        super().__init__(self._message())

    def _message(self) -> str:
        parts: list[str] = []
        for item in self.locked_items[:6]:
            owner = str(item.get("name_zh") or item.get("target_key") or "").strip()
            scope = str(item.get("lock_scope") or "")
            scope_text = {
                DOMAIN: "（随所属业务域锁定）",
                ENTITY: "（随所属对象锁定）",
            }.get(scope, "")
            reason = str(item.get("reason") or "").strip()
            parts.append(f"{owner}{scope_text}" + (f"，原因：{reason}" if reason else ""))
        suffix = "" if len(self.locked_items) <= 6 else f" 等 {len(self.locked_items)} 项"
        return (
            f"{len(self.locked_items)} 项已被锁定，未做任何修改："
            + "；".join(parts)
            + f"{suffix}。{UNLOCK_HINT}"
        )

    def payload(self) -> dict[str, Any]:
        return {
            "success": False,
            "error_code": "ontology_locked",
            "error": str(self),
            "locked_items": self.locked_items,
            "unlock_hint": UNLOCK_HINT,
            "retryable": False,
        }


def attribute_target_key(entity_key: Any, attr_key: Any) -> str:
    """属性的锁定位：`对象键.属性键`（属性键在对象内唯一，跨对象可能重名）。"""
    entity = str(entity_key or "").strip()
    attr = str(attr_key or "").strip()
    if entity and attr:
        return f"{entity}.{attr}"
    return attr or entity


def resolve_effective_locks(
    lock_rows: Iterable[Mapping[str, Any]],
    child_keys: Mapping[tuple[str, str], Sequence[tuple[str, str]]] | None = None,
) -> dict[tuple[str, str], dict[str, Any]]:
    """纯函数：把显式锁展开成有效锁（自身 ∪ 祖先级联）。

    - ``lock_rows``：[{target_type, target_key, reason, locked_by, locked_at, cascade, allow_extend}]
    - ``child_keys``：{(父类型, 父键): [(子类型, 子键), ...]}，用于域→对象→属性级联
    """
    effective: dict[tuple[str, str], dict[str, Any]] = {}
    normalized: list[tuple[str, str, Mapping[str, Any]]] = []
    for row in lock_rows or []:
        target_type = str(row.get("target_type") or "").strip()
        target_key = str(row.get("target_key") or "").strip()
        if target_type not in TARGET_TYPES or not target_key:
            continue
        normalized.append((target_type, target_key, row))
        effective[(target_type, target_key)] = {**dict(row), "lock_scope": "self"}
    for target_type, target_key, row in normalized:
        if not bool(row.get("cascade", True)):
            continue
        for child in (child_keys or {}).get((target_type, target_key), ()):  # type: ignore[arg-type]
            if child in effective:
                continue
            effective[child] = {**dict(row), "lock_scope": target_type}
    return effective


def _lock_row_to_mapping(row: OntologyLock) -> dict[str, Any]:
    return {
        "target_type": str(row.target_type or "").strip(),
        "target_key": str(row.target_key or "").strip(),
        "cascade": bool(row.cascade if row.cascade is not None else True),
        "allow_extend": bool(row.allow_extend),
        "reason": str(row.reason or "").strip(),
        "locked_by": row.locked_by,
        "locked_at": row.locked_at.isoformat() if row.locked_at else None,
    }


async def load_effective_locks(
    db: AsyncSession, *, ontology_id: int
) -> dict[tuple[str, str], dict[str, Any]]:
    """读取该本体当前的有效锁（显式锁 + 域/对象级级联）。"""
    rows = (
        (
            await db.execute(
                select(OntologyLock).where(
                    OntologyLock.ontology_id == ontology_id,
                    OntologyLock.unlocked_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return {}
    domains = (
        (await db.execute(select(OntologyDomain).where(OntologyDomain.ontology_id == ontology_id)))
        .scalars()
        .all()
    )
    entities = (
        (await db.execute(select(OntologyEntity).where(OntologyEntity.ontology_id == ontology_id)))
        .scalars()
        .all()
    )
    attributes = (
        (
            await db.execute(
                select(OntologyAttribute).where(OntologyAttribute.ontology_id == ontology_id)
            )
        )
        .scalars()
        .all()
    )
    domain_key_by_id = {int(row.id): str(row.domain_key or "").strip() for row in domains}
    entity_key_by_id = {int(row.id): str(row.entity_key or "").strip() for row in entities}
    children: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for entity in entities:
        entity_key = entity_key_by_id.get(int(entity.id), "")
        if not entity_key:
            continue
        domain_key = domain_key_by_id.get(int(entity.domain_id or 0), "")
        if domain_key:
            children.setdefault((DOMAIN, domain_key), []).append((ENTITY, entity_key))
    for attribute in attributes:
        entity_key = entity_key_by_id.get(int(attribute.entity_id or 0), "")
        if not entity_key:
            continue
        children.setdefault((ENTITY, entity_key), []).append(
            (ATTRIBUTE, attribute_target_key(entity_key, str(attribute.attr_key or "")))
        )
    return resolve_effective_locks([_lock_row_to_mapping(row) for row in rows], children)


async def assert_not_locked(
    db: AsyncSession,
    *,
    ontology_id: int,
    targets: Sequence[tuple[str, str]],
) -> None:
    """写门禁：本次要写的目标里只要有一个命中锁，就整批拒绝。"""
    if not targets:
        return
    effective = await load_effective_locks(db, ontology_id=ontology_id)
    if not effective:
        return
    hits: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for target_type, target_key in targets:
        key = (str(target_type or "").strip(), str(target_key or "").strip())
        if not key[0] or not key[1] or key in seen:
            continue
        info = effective.get(key)
        if not info:
            continue
        seen.add(key)
        hits.append({**info, "target_type": key[0], "target_key": key[1]})
    if hits:
        raise OntologyLockedError(hits)


async def lock_targets(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    targets: Sequence[Mapping[str, Any]],
    reason: str = "",
    user_id: int | None = None,
    cascade: bool = True,
    allow_extend: bool = False,
) -> dict[str, Any]:
    """加锁（幂等：同一目标已锁则更新原因/开关）。仅 REST / UI 调用。"""
    existing = {
        (str(row.target_type or "").strip(), str(row.target_key or "").strip()): row
        for row in (
            (
                await db.execute(
                    select(OntologyLock).where(
                        OntologyLock.ontology_id == ontology_id,
                        OntologyLock.unlocked_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
    }
    locked: list[dict[str, Any]] = []
    for target in targets or []:
        target_type = str(target.get("target_type") or "").strip()
        target_key = str(target.get("target_key") or "").strip()
        if target_type not in TARGET_TYPES or not target_key:
            continue
        row = existing.get((target_type, target_key))
        if row is None:
            row = OntologyLock(
                ontology_id=ontology_id,
                project_id=project_id,
                target_type=target_type,
                target_key=target_key,
            )
            db.add(row)
        row.cascade = bool(cascade)
        row.allow_extend = bool(allow_extend)
        row.reason = str(reason or "").strip() or None
        row.locked_by = user_id
        row.unlocked_at = None
        row.unlocked_by = None
        locked.append({"target_type": target_type, "target_key": target_key})
    await db.commit()
    return {"locked": locked, "locked_count": len(locked)}


async def unlock_targets(
    db: AsyncSession,
    *,
    ontology_id: int,
    targets: Sequence[Mapping[str, Any]],
    user_id: int | None = None,
) -> dict[str, Any]:
    """解锁。**上级仍锁定时拒绝**（必须先解上级，不允许越级单独解锁）。"""
    effective = await load_effective_locks(db, ontology_id=ontology_id)
    rows = (
        (
            await db.execute(
                select(OntologyLock).where(
                    OntologyLock.ontology_id == ontology_id,
                    OntologyLock.unlocked_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    from datetime import datetime

    unlocked: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    for target in targets or []:
        target_type = str(target.get("target_type") or "").strip()
        target_key = str(target.get("target_key") or "").strip()
        if not target_type or not target_key:
            continue
        info = effective.get((target_type, target_key))
        if info and str(info.get("lock_scope") or "") != "self":
            blocked.append(
                {
                    "target_type": target_type,
                    "target_key": target_key,
                    "reason": f"上级{info.get('lock_scope')}仍处于锁定状态，请先解锁上级。",
                }
            )
            continue
        for row in rows:
            if (
                str(row.target_type or "").strip() == target_type
                and str(row.target_key or "").strip() == target_key
            ):
                row.unlocked_at = datetime.utcnow()
                row.unlocked_by = user_id
                unlocked.append({"target_type": target_type, "target_key": target_key})
    await db.commit()
    return {"unlocked": unlocked, "unlocked_count": len(unlocked), "blocked": blocked}


async def list_locks(db: AsyncSession, *, ontology_id: int) -> list[dict[str, Any]]:
    rows = (
        (
            await db.execute(
                select(OntologyLock).where(
                    OntologyLock.ontology_id == ontology_id,
                    OntologyLock.unlocked_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            **_lock_row_to_mapping(row),
            "id": int(row.id),
            "project_id": row.project_id,
            "allow_extend": bool(row.allow_extend),
        }
        for row in rows
    ]
