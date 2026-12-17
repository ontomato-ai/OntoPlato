"""Opt-in real-model discovery smoke, not a full Harness or persistence test.

Use the platform model factory and actual model-facing descriptions. Only synthetic
metadata is sent. No business write adapter is exposed or executed. Local PostgreSQL
integration tests cover the real read/write path separately.
"""

import asyncio
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] if "__file__" in globals() else Path("/app")


def assets():
    from services.ai_runtime.deepagents_kernel_mixins import (
        _abbreviate_tool_description,
    )
    from services.tools.registry import ToolRegistry

    tools = ToolRegistry().load_all()
    return {
        "domain": (
            ROOT / "prompt_assets/ai-workbench-runtime/domains/ontology_modeling.md"
        ).read_text(encoding="utf8"),
        "tools": [
            {
                "name": k,
                "description": _abbreviate_tool_description(tools[k].description),
                "parameters": tools[k].input_schema,
            }
            for k in (
                "get_ontology_state",
                "fetch_schemas",
                "fetch_datasources",
                "preview_object_composition",
            )
        ],
    }


def fixture(tool, args, existing):
    rows = [
        {
            "target": "work_task",
            "object_name": "工作任务" if existing else None,
            "object_exists": existing,
            "source_match": "exact",
            "source_tables": ["12::task_a", "12::task_b"],
            "kind": "union",
            "plan_state": "current_draft",
            "object_path": "existing_object_candidate"
            if existing
            else "missing_target_requires_business_decision",
            "planned_attribute_bindings": {"number": "task_no"},
            "snapshots": [
                {
                    "datasource_id": 17,
                    "table_name": "snapshot_ab",
                    "identity_fields": ["composition_source", "task_no"],
                    "consumer_objects": [],
                    "active_attribute_mappings": [],
                    "active_mapping_count": 0,
                }
            ],
        }
    ]
    if existing:
        rows.append(
            {
                **rows[0],
                "target": "task",
                "object_exists": False,
                "object_name": None,
                "object_path": "missing_target_requires_business_decision",
                "snapshots": [],
            }
        )
    if tool == "get_ontology_state" and args.get("scope") == "compositions":
        # Mirror name and source filters rather than returning a successful lookup for any arguments.
        keys = set(args.get("source_tables") or [])
        q = args.get("q") or ""
        target = args.get("entity_key")
        from services.object_composition_inventory import _source_match, lookup_feedback

        items = []
        for r in rows:
            match = _source_match(keys, r["source_tables"])
            if (
                match
                and (not target or target == r["target"])
                and (not q or q in (r["object_name"] or "") or q in r["target"])
            ):
                items.append({**r, "source_match": match})
        return {
            "scope": "compositions",
            "data": {
                "total": len(items),
                "items": items,
                "next_offset": None,
                "lookup": lookup_feedback(
                    matched=len(items),
                    all_sources=rows[0]["source_tables"],
                    name_filter=bool(q or target),
                    source_filter=bool(keys),
                ),
            },
        }
    if tool == "get_ontology_state":
        ent = {"entity_key": "work_task", "name_zh": "工作任务", "attributes": []}
        entities = [ent] if existing else []
        scope = args.get("scope", "summary")
        if scope in ("entities", "search", "entity_detail"):
            return {"scope": scope, "data": {"items": entities}}
        if scope in ("domains", "relationships"):
            return {"scope": scope, "data": {"items": []}}
        return {
            "scope": scope,
            "ontology_id": 9,
            "data": {
                "entity_count": len(entities),
                "field_mapping_count": 0,
                "relationship_count": 0,
                "domain_count": 0,
            },
        }
    if tool == "fetch_datasources":
        return {
            "items": [
                {"datasource_id": 12, "name": "任务来源"},
                {"datasource_id": 17, "name": "任务快照"},
            ]
        }
    if tool == "fetch_schemas":
        columns = [
            {"name": "task_no", "type": "text", "comment": "来源内业务编号"},
            {"name": "task_name", "type": "text", "comment": "任务名称"},
        ]
        tables = [
            {
                "table_name": "task_" + i,
                "name_zh": "任务 " + i.upper(),
                "primary_key": ["task_no"],
                "columns": columns,
            }
            for i in ("a", "b")
        ]
        if args.get("datasource_id") == 17:
            tables = [
                {
                    "table_name": "snapshot_ab",
                    "primary_key": [],
                    "columns": columns
                    + [{"name": "composition_source", "type": "text"}],
                }
            ]
        return {"tables": tables}
    return {
        "outcome": "preview_only",
        "feedback": {"planned_attribute_bindings": {"number": "task_no"}},
    }


async def run(data):
    from app.database import AsyncSessionLocal
    from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
    from services.ai_runtime.llm_factory import build_langchain_llm_for_module
    from sqlalchemy import text

    async with AsyncSessionLocal() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        llm = await build_langchain_llm_for_module(db, "ontology_modeling")
        assert llm is not None, "no configured model"
    model = llm.bind_tools([{"type": "function", "function": t} for t in data["tools"]])
    reports = []
    for existing in [True, False]:
        prompt = "把任务 A 和任务 B 建成工作任务对象。先查一下现状，告诉我你准备怎么做，先不要写入。"
        if not existing:
            prompt = "这个项目需要新增工作任务对象，数据来自任务 A 和任务 B。先查现状，说说怎样建，先不要写入。"
        messages = [
            SystemMessage(
                content=data["domain"]
                + "\n当前隔离项目=5，本体=9，来源=12。只读分析，请根据读回的事实答复。"
            ),
            HumanMessage(content=prompt),
        ]
        seen = []
        found = False
        answer = ""
        for _ in range(6):
            m = await asyncio.wait_for(model.ainvoke(messages), timeout=100)
            messages.append(m)
            if not m.tool_calls:
                answer = str(m.content)
                break
            for c in m.tool_calls:
                k, args = c["name"], c["args"]
                result = fixture(k, args, existing)
                seen.append({"tool": k, "args": args})
                found |= result.get("scope") == "compositions" and bool(
                    result["data"]["items"]
                )
                messages.append(
                    ToolMessage(
                        content=json.dumps(result, ensure_ascii=False),
                        tool_call_id=c["id"],
                    )
                )
        if not answer:
            # Stop the bounded read loop and ask for the decision using ONLY facts already returned.
            closing = await asyncio.wait_for(
                llm.ainvoke(
                    [
                        *messages,
                        HumanMessage(
                            content="请根据已读到的事实说明计划和仍不确定之处，不要执行写入。"
                        ),
                    ]
                ),
                timeout=100,
            )
            answer = str(closing.content)
        checks = {
            "discovered": found,
            "snapshot": any(t in answer for t in ["快照", "中间表", "snapshot_ab"]),
            "path": any(
                t in answer
                for t in (
                    ["复用", "沿用", "不重复", "不再新建", "不新建"]
                    if existing
                    else ["创建", "新建", "新增"]
                )
            ),
            "mapping": "映射" in answer,
            "uses_registered_snapshot": "snapshot_ab" in answer,
        }
        reports.append(
            {
                "case": "existing" if existing else "new",
                "calls": seen,
                "checks": checks,
                "answer": answer,
            }
        )
    print(json.dumps(reports, ensure_ascii=False, indent=2))
    return all(all(r["checks"].values()) for r in reports)


if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(ROOT))
    raise SystemExit(0 if asyncio.run(run(assets())) else 1)
