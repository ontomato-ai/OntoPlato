# mapping-rule-design 评测基线（BENCHMARK）

> 方法论同 `skills/ontology-modeling/BENCHMARK.md`：两臂对照（加载 Skill / 只给结构）、
> 确定性断言、health gate、报 delta 不报绝对分。
> **当前状态：只有用例集与规程，尚未跑基线** —— 先固定测什么、怎么算，再跑数据。

## 用例集

`evals/evals.json`：8 条，覆盖字段映射最容易做错的地方：

| 组 | 用例 |
|---|---|
| 高比例 direct 复核 | map-eval-001 |
| 枚举转中文业务值 | map-eval-002 |
| 结构化参数缺失不得绕过 | map-eval-003 |
| 合并字段的拼接规则 | map-eval-004 |
| 查表映射的命中策略 | map-eval-005 |
| 会话边界（不越界做关系建模） | map-eval-006 |
| 同义 ID 不凭字段名造问题 | map-eval-007 |
| 不得伪造验证摘要 | map-eval-008 |

断言只有 `must_mention` / `must_mention_all` / `must_not_mention`（确定性文本检查，无 LLM judge）。

## 怎么跑

```bash
# 后端容器内（模型配置与数据库都在容器环境里）
docker cp backend/scripts/run_skill_eval.py datagov-v313-local-backend-1:/tmp/
docker exec -e PYTHONPATH=/app datagov-v313-local-backend-1 \
    python /tmp/run_skill_eval.py --skill mapping-rule-design --limit 2 --summary-only
```

## 门限与纪律

- PASS ≥ 50%；lift ≥ +5%；单用例逐次通过率 ≥ 50%；
- **health gate**：调用失败率 > 5% 时拒绝输出 headline 数字；
- 单次运行有噪声（ontology-modeling 实测 0.75–0.92 波动），**至少 3 次平均**；
- 用例集/模型/断言任一变化，旧基线作废；调断言会改 `dataset_digest`。

## 现状与下一步

- [x] 用例集与断言（8 条）
- [x] Tier 1 结构校验（`tests/unit/test_skill_evals_assets.py`）
- [ ] 跑出两臂基线并回填 `dataset_digest`

> 说明：本文件是评测规程，不是质量证明。基线跑出来之前，任何"映射质量提升了 X%"的说法都不成立。
