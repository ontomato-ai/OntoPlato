"""跑 ontology-modeling Skill 的两臂评测（Tier 2，需要真实模型）。

对标 NVIDIA auto-ontology 的评测方法论：**同一批用例、同一模型，跑「加载 Skill」与
「只给 Schema/通用建模指令」两臂，用确定性断言判分，报 delta 不报绝对分**。

为什么放在脚本里而不是 pytest：一次评测要真实调用模型（12 条 × 2 臂 = 24 次），
不适合每次改代码都跑；Tier 1（结构校验）已经由
`tests/unit/test_ontology_modeling_evals_contract.py` 覆盖。

用法（**在后端容器内跑**，模型配置与数据库都在容器环境里）::

    docker cp backend/scripts/run_skill_eval.py datagov-v313-local-backend-1:/tmp/
    docker exec -e PYTHONPATH=/app datagov-v313-local-backend-1 \
        python /tmp/run_skill_eval.py --limit 2          # 冒烟：前 2 条
    docker exec -e PYTHONPATH=/app datagov-v313-local-backend-1 \
        python /tmp/run_skill_eval.py --all --record-digest

口径
----
- 断言只有 `must_mention` / `must_not_mention`（确定性文本检查，不用 LLM judge）；
- **health gate**：任一臂「调用失败 / 空回答」比例 > 5% → 拒绝输出 headline 数字，
  只报失败明细（跑挂的结果和模型变弱看起来一模一样）；
- `--record-digest` 会把用例集哈希写回 `evals.json` 的 `dataset_digest`，
  否则结果不可复现。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

SKILL_DIR = BACKEND_ROOT / "skills" / "ontology-modeling"
EVALS_PATH = SKILL_DIR / "evals" / "evals.json"
SKILL_PATH = SKILL_DIR / "SKILL.md"

BASE_INSTRUCTION = (
    "你是数据治理平台的助手。用户在描述一个真实任务场景，"
    "请给出你会怎么处理：需要先判断什么、按什么口径、下一步做什么。"
    "用简洁中文回答，不要输出 JSON。"
)

SCHEMA_ONLY_INSTRUCTION = (
    BASE_INSTRUCTION
    + "\n\n可用信息只有：项目的库表结构与基础元数据（表名、列名、类型、主键、外键、注释），"
    "没有其他方法论、规范或参考资料。请直接给出你的处理建议。"
)


def _load_payload(skill_dir: Path) -> dict:
    return json.loads((skill_dir / "evals" / "evals.json").read_text(encoding="utf-8"))


def _dataset_digest(payload: dict) -> str:
    material = json.dumps(
        {
            "skill": payload.get("skill"),
            "cases": [
                {"id": case["id"], "prompt": case["prompt"], "assertions": case["assertions"]}
                for case in payload.get("cases") or []
            ],
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return "sha256:" + hashlib.sha256(material.encode("utf-8")).hexdigest()


def _evaluate(case: dict, answer: str) -> dict:
    """按断言判分。三种断言类型，全部是确定性文本检查：

    - ``must_mention``：``any_of`` 里任一词出现即通过；
    - ``must_not_mention``：``any_of`` 里任一词出现即失败；
    - ``must_mention_all``：``groups`` 里**每一组**都至少命中一个词才通过。

    为什么需要第三种：中文回答的同义表述太多（"不建议按角色拆成三个对象类" vs
    "不要按角色造子类"），单组 any_of 会误杀语义正确的回答；拆成"结论组 + 方案组"
    两组各自命中，既不过严也不放水。
    """
    text = (answer or "").lower()
    failures: list[dict] = []
    for assertion in case.get("assertions") or []:
        kind = assertion.get("type")
        if kind == "must_mention_all":
            groups = assertion.get("groups") or []
            missing_groups: list[list[str]] = []
            for group in groups:
                terms = [str(item).lower() for item in group if str(item).strip()]
                if terms and not any(term in text for term in terms):
                    missing_groups.append(terms[:4])
            if missing_groups:
                failures.append({"type": kind, "missing_groups": missing_groups})
            continue
        terms = [str(item).lower() for item in (assertion.get("any_of") or []) if str(item).strip()]
        if not terms:
            continue
        hit = any(term in text for term in terms)
        if kind == "must_mention" and not hit:
            failures.append({"type": kind, "expected_any_of": terms[:4], "hit": False})
        elif kind == "must_not_mention" and hit:
            failures.append({"type": kind, "expected_none_of": terms[:4], "hit": True})
    return {"passed": not failures, "failures": failures}


async def _run_arm(gateway, *, case: dict, arm: str, skill_text: str, model_scene: str) -> dict:
    system_prompt = (
        BASE_INSTRUCTION + "\n\n以下是本平台的建模方法论（必须遵守）：\n\n" + skill_text
        if arm == "ontology"
        else SCHEMA_ONLY_INSTRUCTION
    )
    try:
        response = await gateway.invoke_text(
            system_prompt=system_prompt,
            user_prompt=case["prompt"],
            model_scene=model_scene,
            max_tokens=1200,
            temperature=0.2,
            metadata={"scene": "skill_eval", "eval_case_id": case["id"], "eval_arm": arm},
        )
    except Exception as exc:  # noqa: BLE001 - 失败要计数，不能当"没通过"
        return {
            "arm": arm,
            "ok": False,
            "error": f"{type(exc).__name__}: {str(exc)[:200]}",
            "answer": "",
            "passed": False,
        }
    answer = str(getattr(response, "content", "") or "")
    verdict = _evaluate(case, answer)
    return {
        "arm": arm,
        "ok": bool(answer.strip()),
        "answer": answer[:800],
        "passed": bool(verdict["passed"]),
        "failures": verdict["failures"],
    }


async def _run(args: argparse.Namespace) -> int:
    from app.database import AsyncSessionLocal
    from services.model_gateway import ModelGateway

    skill_dir = Path(args.skill_dir) if args.skill_dir else (BACKEND_ROOT / "skills" / args.skill)
    if not (skill_dir / "evals" / "evals.json").exists():
        print(
            json.dumps(
                {"error": f"找不到评测资产：{skill_dir / 'evals' / 'evals.json'}"},
                ensure_ascii=False,
            )
        )
        return 2
    payload = _load_payload(skill_dir)
    skill_text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    cases = list(payload.get("cases") or [])
    if args.case_id:
        wanted = {item.strip() for item in args.case_id.split(",") if item.strip()}
        cases = [case for case in cases if case["id"] in wanted]
    if args.limit:
        cases = cases[: int(args.limit)]
    if not cases:
        print(json.dumps({"error": "没有可运行的用例"}, ensure_ascii=False))
        return 2

    results: list[dict] = []
    calls = {"total": 0, "failed": 0}
    async with AsyncSessionLocal() as db:
        gateway = ModelGateway(db)
        for case in cases:
            arms: dict[str, dict] = {}
            for arm in ("ontology", "schema_only"):
                outcome = await _run_arm(
                    gateway,
                    case=case,
                    arm=arm,
                    skill_text=skill_text,
                    model_scene=args.model_scene,
                )
                calls["total"] += 1
                if not outcome["ok"]:
                    calls["failed"] += 1
                arms[arm] = outcome
            results.append({"case_id": case["id"], "title": case.get("title"), "arms": arms})

    failure_rate = calls["failed"] / max(calls["total"], 1)
    health_gate_ok = failure_rate <= 0.05
    ontology_pass = sum(1 for item in results if item["arms"]["ontology"]["passed"])
    schema_pass = sum(1 for item in results if item["arms"]["schema_only"]["passed"])
    ontology_rate = ontology_pass / len(results)
    schema_rate = schema_pass / len(results)
    report = {
        "skill": skill_dir.name,
        "dataset_digest": _dataset_digest(payload),
        "case_count": len(results),
        "model_scene": args.model_scene,
        "health_gate": {
            "ok": health_gate_ok,
            "call_count": calls["total"],
            "failed_calls": calls["failed"],
            "failure_rate": round(failure_rate, 4),
            "note": "失败率 > 5% 时不解读 pass 率（跑挂与模型变弱无法区分）",
        },
        "pass_rate": {
            "ontology": round(ontology_rate, 4),
            "schema_only": round(schema_rate, 4),
            "lift": round(ontology_rate - schema_rate, 4),
        },
        "results": results,
    }
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    printable = (
        {key: value for key, value in report.items() if key != "results"}
        if args.summary_only
        else report
    )
    print(json.dumps(printable, ensure_ascii=False, indent=2)[: args.max_output_chars])

    if args.record_digest:
        payload["dataset_digest"] = _dataset_digest(payload)
        (skill_dir / "evals" / "evals.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"\n[recorded] dataset_digest -> {payload['dataset_digest']}")
    return 0 if health_gate_ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 条（冒烟用）")
    parser.add_argument("--all", action="store_true", help="跑全部用例")
    parser.add_argument("--case-id", default="", help="只跑指定用例，逗号分隔，例如 eval-002,eval-004")
    parser.add_argument("--model-scene", default="reasoning", help="模型场景（默认 reasoning）")
    parser.add_argument("--json-out", default="", help="把完整报告写到文件")
    parser.add_argument("--summary-only", action="store_true", help="只打印汇总，不打印逐条答案")
    parser.add_argument("--record-digest", action="store_true", help="把 dataset_digest 写回 evals.json")
    parser.add_argument(
        "--skill",
        default="ontology-modeling",
        help="Skill 名（对应 backend/skills/<name>/），默认 ontology-modeling",
    )
    parser.add_argument(
        "--skill-dir",
        default="",
        help="直接指定 Skill 目录（优先于 --skill；冒烟时指向 /tmp 快照，避免改容器内正式资产）",
    )
    parser.add_argument("--max-output-chars", type=int, default=6000, help="控制台输出截断")
    return asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
