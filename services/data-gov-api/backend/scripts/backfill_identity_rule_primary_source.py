"""一次性：把「身份规则缺主来源表/数据源」的存量实体按来源引用补齐（默认 dry-run）。

背景（2026-09-30，项目 395 真机）：
    主来源表的信息天然存在于 `ontology_entities.source_refs[].table_name` / `.datasource_id`，
    但自动化/直连建模写出的 `source_refs[].identity_rule` 里常常没有 `primary_source_table` / `datasource_id`，
    而发布检查/身份样本校验只读后者 ⇒ 误报「请选择对象身份的主来源表」。
    写入侧已在 `ontology_repository._normalize_entity_source_refs` 收敛（补缺键）；本脚本处理**存量**。

用法：
    python -m scripts.backfill_identity_rule_primary_source                # 全量 dry-run（只打印）
    python -m scripts.backfill_identity_rule_primary_source --project 395  # 只跑某项目
    python -m scripts.backfill_identity_rule_primary_source --project 395 --apply   # 真正写入

安全性：只补**缺的**键，绝不覆盖已有值；`--apply` 时逐条打印 before/after 并提交。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

sys.path.insert(0, ".")

from sqlalchemy import select  # noqa: E402

from app.database import AsyncSessionLocal  # noqa: E402
from app.models import OntologyEntity  # noqa: E402


def _plan_fix(refs: list) -> tuple[list, list[str]]:
    """按来源引用补齐第一条 ref 的 identity_rule；返回 (新 refs, 说明列表)。

    同时**清掉过期的样本校验结论**：身份规则一改，旧的 `sample_validation`（里面可能写着
    「请选择对象身份的主来源表」这类**已经不再成立**的报错）就必须失效，否则 UI 会一直显示旧错。
    """

    notes: list[str] = []
    if not isinstance(refs, list) or not refs:
        return refs, notes
    head = refs[0]
    if not isinstance(head, dict):
        return refs, notes
    rule = head.get("identity_rule")
    if not isinstance(rule, dict) or not rule:
        return refs, notes
    filled = dict(rule)
    table_name = str(head.get("table_name") or "").strip()
    if not str(filled.get("primary_source_table") or "").strip() and table_name:
        filled["primary_source_table"] = table_name
        notes.append(f"primary_source_table ← {table_name}")
    if not str(filled.get("datasource_id") or filled.get("data_source_id") or "").strip():
        try:
            datasource_id = int(head.get("datasource_id") or 0)
        except (TypeError, ValueError):
            datasource_id = 0
        if datasource_id > 0:
            filled["datasource_id"] = datasource_id
            notes.append(f"datasource_id ← {datasource_id}")
    if not notes:
        return refs, notes
    if filled.get("sample_validation"):
        filled.pop("sample_validation", None)
        notes.append("清掉过期的 sample_validation（改完规则后必须重算）")
    return [{**head, "identity_rule": filled}, *refs[1:]], notes


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=int, default=0, help="只处理该项目（0=全部）")
    parser.add_argument("--apply", action="store_true", help="真正写入（默认只 dry-run）")
    args = parser.parse_args()

    changed = 0
    async with AsyncSessionLocal() as db:
        stmt = select(OntologyEntity)
        if args.project:
            stmt = stmt.where(OntologyEntity.project_id == int(args.project))
        entities = (await db.execute(stmt)).scalars().all()
        for entity in entities:
            new_refs, notes = _plan_fix(entity.source_refs if isinstance(entity.source_refs, list) else [])
            if not notes:
                continue
            changed += 1
            print(f"[{'APPLY' if args.apply else 'DRY'}] entity {entity.id} / {entity.entity_key} ⇒ " + "; ".join(notes))
            if args.apply:
                entity.source_refs = new_refs
        if args.apply and changed:
            await db.commit()
    print(f"共 {changed} 个实体需要补齐（{'已写入' if args.apply else 'dry-run，未写入'}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
