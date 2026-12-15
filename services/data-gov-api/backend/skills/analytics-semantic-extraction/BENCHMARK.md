# analytics-semantic-extraction 评测基线（BENCHMARK）

> 方法论同 `skills/ontology-modeling/BENCHMARK.md`：两臂对照（加载 Skill / 只给结构）、
> 确定性断言、health gate、报 delta 不报绝对分。
> **当前状态：只有用例集与规程，尚未跑基线**。

## 用例集

`evals/evals.json`：8 条，覆盖问数语义最容易做错的地方：

| 组 | 用例 |
|---|---|
| 值域清单不重复列（归本体属性说明） | ana-eval-001 |
| 统计口径写全（聚合/时间/去重/范围） | ana-eval-002 |
| 术语必须带别名或边界 | ana-eval-003 |
| 资产类型只能是 term/rule（不造 metric） | ana-eval-004 |
| 同一语义只在一个通道 | ana-eval-005 |
| 映射规则未就绪不阻断本轮 | ana-eval-006 |
| 默认过滤要写触发条件 | ana-eval-007 |
| 不编造项目不存在的口径 | ana-eval-008 |

断言只有 `must_mention` / `must_mention_all`（确定性文本检查，无 LLM judge）。

## 怎么跑

```bash
# 后端容器内（模型配置与数据库都在容器环境里）
docker cp backend/scripts/run_skill_eval.py datagov-v313-local-backend-1:/tmp/
docker exec -e PYTHONPATH=/app datagov-v313-local-backend-1 \
    python /tmp/run_skill_eval.py --skill analytics-semantic-extraction --limit 2 --summary-only
```

## 门限与纪律

- PASS ≥ 50%；lift ≥ +5%；单用例逐次通过率 ≥ 50%；
- **health gate**：调用失败率 > 5% 时拒绝输出 headline 数字；
- 单次运行有噪声，**至少 3 次平均**；
- 用例集/模型/断言任一变化，旧基线作废。

## 现状与下一步

- [x] 用例集与断言（8 条）
- [x] Tier 1 结构校验（`tests/unit/test_skill_evals_assets.py`）
- [ ] 跑出两臂基线并回填 `dataset_digest`

> 说明：本文件是评测规程，不是质量证明。
