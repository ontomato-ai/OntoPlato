"""结构化检索 A/B：全量向量 top-k vs 字面兜底 vs 结构化事实。

用法（在 backend 目录、容器内或能连测试库的环境运行）：
    python -m scripts.structured_retrieval_ab \
        --project-id 611 --source-id 180 \
        --questions tests/fixtures/330kv_retrieval_questions.json

输出每题的 vector_hit / lexical_hit，以及汇总；结构化答案取问题集里的
`structured_answer`（由解析器生成），用于人工核对/回归对照。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy import text

from app.database import AsyncSessionLocal
from services.knowledge_chunk_vector_search import search_chunk_embeddings
from services.knowledge_index_policy import decide_chunk_index
from services.memory.embedder import RemoteConfiguredEmbedder
from services.structured_fact_store import query_facts


def _vector_hit(item: dict[str, Any], joined: str) -> bool | None:
    if item.get("answer_type") == "count":
        return None
    answer = item.get("answer")
    if isinstance(answer, list):
        return all(str(part) in joined for part in answer)
    return str(answer) in joined


async def _lexical_hit(
    db,
    *,
    project_id: int,
    source_id: int,
    item: dict[str, Any],
) -> bool | None:
    if item.get("answer_type") == "count":
        return None
    terms = [str(term) for term in item.get("primary_terms") or [] if str(term).strip()]
    if not terms:
        return None
    conditions = " AND ".join(f"content ILIKE :t{index}" for index in range(len(terms)))
    params = {f"t{index}": f"%{term}%" for index, term in enumerate(terms)}
    found = await db.scalar(text(
        "SELECT 1 FROM document_chunks WHERE project_id=:project_id "
        "AND document_id=:document_id AND " + conditions + " LIMIT 1"
    ), {
        "project_id": int(project_id),
        "document_id": f"knowledge-source-{int(source_id)}",
        **params,
    })
    return bool(found)


async def _structured_hit(
    db,
    *,
    project_id: int,
    source_id: int,
    item: dict[str, Any],
) -> bool | None:
    if item.get("answer_type") == "count":
        return None
    terms = [str(term) for term in item.get("primary_terms") or [] if str(term).strip()]
    answer = item.get("answer")
    if isinstance(answer, list):
        terms.extend(str(part) for part in answer if str(part).strip())
    if not terms:
        return None
    rows = []
    for term in terms:
        rows.extend(await query_facts(
            db,
            project_id=int(project_id),
            source_id=int(source_id),
            fact_type="all",
            query=term,
            limit=100,
        ))
    blob = json.dumps([row.get("payload") for row in rows], ensure_ascii=False)
    if isinstance(answer, list):
        return all(str(part) in blob for part in answer)
    return str(answer) in blob


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-id", type=int, default=611)
    parser.add_argument("--source-id", type=int, default=180)
    parser.add_argument(
        "--questions",
        type=Path,
        default=Path("tests/fixtures/330kv_retrieval_questions.json"),
    )
    parser.add_argument("--vector-limit", type=int, default=20)
    parser.add_argument(
        "--policy-sample",
        type=Path,
        default=None,
        help="可选：对一份混合文档做 selective 筛选对照（叙述段保留、机器标签剔除）。",
    )
    args = parser.parse_args()

    if args.policy_sample:
        text = args.policy_sample.read_text(encoding="utf-8")
        chunks = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
        decisions = [decide_chunk_index(part, policy="selective") for part in chunks]
        print(json.dumps({
            "sample": str(args.policy_sample),
            "chunk_total": len(chunks),
            "selected": sum(1 for item in decisions if item.should_index),
            "skipped": sum(1 for item in decisions if not item.should_index),
            "decisions": [
                {"reason": item.reason, "score": round(item.score, 3), "head": chunk[:80]}
                for chunk, item in zip(chunks, decisions)
            ],
        }, ensure_ascii=False, indent=2))
        return

    questions = json.loads(args.questions.read_text(encoding="utf-8"))
    embedder = RemoteConfiguredEmbedder()
    async with AsyncSessionLocal() as db:
        vectors = await embedder.embed_batch([item["question"] for item in questions], batch_size=16)
        rows = []
        for item, vector in zip(questions, vectors):
            results = await search_chunk_embeddings(
                db,
                project_id=args.project_id,
                query_embedding=vector,
                limit=args.vector_limit,
                evidence_scope={"source_ids": [args.source_id]},
            )
            joined = "\n".join(str(result.get("content") or "") for result in results)
            rows.append({
                "id": item.get("id"),
                "answer_type": item.get("answer_type"),
                "vector_hit": _vector_hit(item, joined),
                "lexical_hit": await _lexical_hit(
                    db,
                    project_id=args.project_id,
                    source_id=args.source_id,
                    item=item,
                ),
                "structured_hit": await _structured_hit(
                    db,
                    project_id=args.project_id,
                    source_id=args.source_id,
                    item=item,
                ),
                "structured_answer": item.get("structured_answer"),
            })
    evaluated = [row for row in rows if row["vector_hit"] is not None]
    print(json.dumps({
        "project_id": args.project_id,
        "source_id": args.source_id,
        "questions": len(rows),
        "vector_hit": sum(1 for row in evaluated if row["vector_hit"]),
        "vector_evaluated": len(evaluated),
        "lexical_hit": sum(1 for row in rows if row["lexical_hit"]),
        "lexical_evaluated": sum(1 for row in rows if row["lexical_hit"] is not None),
        "structured_hit": sum(1 for row in rows if row["structured_hit"]),
        "structured_evaluated": sum(1 for row in rows if row["structured_hit"] is not None),
        "rows": rows,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
