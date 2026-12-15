"""只读盘点：发布计划是否真的随快照下发了 `relation_fetch_spec/v1`（覆盖到每条关系）。

为什么需要它（2026-09-17 真机教训）：`relation_fetch_spec` 最初被加在
`ontology_snapshot_service.normalize_ontology_snapshot()`，而运行时快照走的是
`app/api/plugin_runtime_context.py` 的 `_normalize_ontology_class/_normalize_ontology_relationship`
——两条路径互不相交，于是字段**从未下发**，data-sync 一直静默回退旧 `relationship_rule`，
而单测全绿（单测喂的是自己构造的快照，走的是被改的那条路）。本脚本用**真机数据**
复刻运行时组装方式（不写 DB），逐本体报出覆盖率与 issues 分布，专门用来抓这类
「测试绿、真机没生效」的错位。

用法（backend 目录下，或容器内 cwd=/app）：

    python scripts/inventory_relation_fetch_spec_coverage.py
    python scripts/inventory_relation_fetch_spec_coverage.py --project-id 198
    python scripts/inventory_relation_fetch_spec_coverage.py --summary   # 只出汇总数字

输出 JSON 数组（每个本体一条），字段含义：

- `relationships`：该本体的关系总数；
- `with_spec`：带 `relation_fetch_spec` 的条数——**必须等于 relationships**，否则下发点又错了；
- `executable_spec`：`issues` 为空（即真能读驱动行、渲染端点）的条数；
- `issue_codes`：按首个 issue 的 code 计数（`semantic_only` 是正常状态，不算缺陷）。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.database import AsyncSessionLocal  # noqa: E402
from app.api.plugin_runtime_context import (  # noqa: E402
    _normalize_ontology_class,
    _normalize_ontology_relationship,
)
from services.ontology_repository import OntologyRepository  # noqa: E402
from services.ontology_snapshot_service import OntologySnapshotService  # noqa: E402
from services.relation_fetch_spec import attach_relation_fetch_specs  # noqa: E402


async def collect(project_id: int | None, sample_limit: int) -> list[dict]:
    from app.models import OntologyModel  # noqa: E402

    report: list[dict] = []
    async with AsyncSessionLocal() as db:
        statement = select(OntologyModel).order_by(
            OntologyModel.project_id.asc(), OntologyModel.id.asc()
        )
        if project_id is not None:
            statement = statement.where(OntologyModel.project_id == int(project_id))
        for ontology in (await db.execute(statement)).scalars().all():
            model_json = await OntologySnapshotService(OntologyRepository(db)).export_snapshot(
                project_id=ontology.project_id,
                ontology_id=ontology.id,
            )
            snapshot = {
                "namespace": ontology.namespace,
                "classes": [
                    _normalize_ontology_class(item)
                    for item in (model_json.get("classes") or [])
                    if isinstance(item, dict)
                ],
                "relationships": [
                    _normalize_ontology_relationship(item)
                    for item in (
                        model_json.get("relationships") or model_json.get("relations") or []
                    )
                    if isinstance(item, dict)
                ],
            }
            total = len(snapshot["relationships"])
            if not total:
                continue
            enriched = attach_relation_fetch_specs(snapshot)
            with_spec = 0
            executable = 0
            issue_codes: Counter[str] = Counter()
            sample: list[dict] = []
            for relation in enriched["relationships"]:
                spec = relation.get("relation_fetch_spec")
                if not isinstance(spec, dict):
                    continue
                with_spec += 1
                issues = spec.get("issues") or []
                if not issues:
                    executable += 1
                else:
                    issue_codes[str(issues[0].get("code"))] += 1
                if len(sample) < sample_limit:
                    sample.append(
                        {
                            "key": relation.get("relationship_key") or relation.get("edge_name"),
                            "from": spec.get("from_class"),
                            "to": spec.get("to_class"),
                            "driver": spec.get("driver"),
                            "hops": len(spec.get("hops") or []),
                            "issues": issues,
                        }
                    )
            report.append(
                {
                    "project_id": ontology.project_id,
                    "ontology_id": ontology.id,
                    "relationships": total,
                    "with_spec": with_spec,
                    "executable_spec": executable,
                    "issue_codes": dict(issue_codes),
                    "sample": sample,
                }
            )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="只读盘点 relation_fetch_spec 在下发快照里的覆盖率"
    )
    parser.add_argument("--project-id", type=int, default=None, help="限定项目")
    parser.add_argument("--sample-limit", type=int, default=3, help="每个本体附带的样本条数")
    parser.add_argument("--summary", action="store_true", help="只输出汇总数字")
    args = parser.parse_args(argv)

    report = asyncio.run(collect(args.project_id, args.sample_limit))
    total_relationships = sum(item["relationships"] for item in report)
    total_with_spec = sum(item["with_spec"] for item in report)
    total_executable = sum(item["executable_spec"] for item in report)
    incomplete = [
        {"project_id": item["project_id"], "ontology_id": item["ontology_id"]}
        for item in report
        if item["with_spec"] != item["relationships"]
    ]
    summary = {
        "ontologies": len(report),
        "relationships": total_relationships,
        "with_spec": total_with_spec,
        "executable_spec": total_executable,
        # 非空即说明下发点又错位了（或某条关系整理抛异常）
        "ontologies_missing_spec": incomplete,
    }
    if args.summary:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(json.dumps({"summary": summary, "ontologies": report}, ensure_ascii=False, indent=2))
    return 1 if incomplete else 0


if __name__ == "__main__":
    raise SystemExit(main())
