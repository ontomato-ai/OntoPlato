"""高级数据采样策略模块"""
import random
from typing import List, Dict, Any, Tuple, Optional
from dataclasses import dataclass
from enum import Enum


class SamplingStrategy(str, Enum):
    """采样策略"""
    FIRST_N = "first_n"           # 简单前N条（原有逻辑）
    RANDOM = "random"             # 纯随机采样
    RESERVOIR = "reservoir"       # 水库采样（适合大表）
    STRATIFIED = "stratified"     # 分层采样（按字段值分布）
    SPREAD = "spread"             # 均匀散布采样（间隔采样）


@dataclass
class SamplingConfig:
    """采样配置"""
    strategy: SamplingStrategy = SamplingStrategy.SPREAD
    sample_size: int = 100
    # 分层采样专用：按哪些字段分层（空=按所有文本字段）
    stratify_fields: Optional[List[str]] = None
    # 均匀散布专用：采样间隔
    spread_step: Optional[int] = None
    # 随机/水库/分层抽样专用：随机种子（给了就可复现同一批样本）
    seed: Optional[int] = None


def _infer_sampling_buckets(rows: List[Dict[str, Any]]) -> Dict[str, str]:
    """给「挑分层字段」用的粗分桶：只区分 numeric / text / null，**不是类型依据**。

    为什么不做日期桶（2026-09-17 真机审计）：旧实现有
    ``all(len(v) <= 10 and 无字母) → "date"`` 这一档，实测把 ``"1,234"``、``"--"``
    都判成 date。它只影响分层字段的挑选（调用点唯一），但函数名与返回值会误导后来人
    以为这是字段类型。字段类型的事实源只有
    ``services.field_type_contract.analyze_field_type``（带 status/样本/值域依据）；
    这里猜错顶多少挑一个分层字段，不能用来做任何类型决策。
    """
    if not rows:
        return {}
    types = {}
    for col in rows[0].keys():
        sample_vals = [str(r.get(col, "")) for r in rows[:100] if r.get(col) is not None]
        if not sample_vals:
            types[col] = "null"
        elif all(v.replace(".", "", 1).lstrip("-").isdigit() for v in sample_vals[:20] if v):
            types[col] = "numeric"
        else:
            types[col] = "text"
    return types


def _get_spread_indices(total: int, sample_size: int) -> List[int]:
    """计算均匀散布采样的索引"""
    if sample_size >= total:
        return list(range(total))
    step = (total - 1) / (sample_size - 1) if sample_size > 1 else 0
    return [min(int(round(i * step)), total - 1) for i in range(sample_size)]


def _reservoir_sample(rows: List[Dict[str, Any]], k: int, rng: Optional[random.Random] = None) -> List[Dict[str, Any]]:
    """水库采样（Algorithm R），适合大表"""
    rng = rng or random.Random()

    n = len(rows)
    if n <= k:
        return list(rows)

    # 蓄水池
    reservoir = list(rows[:k])
    # 只遍历剩余元素（避免拷贝大列表）
    for i in range(k, n):
        j = rng.randint(0, i)
        if j < k:
            reservoir[j] = rows[i]
    return reservoir


def _stratified_sample(
    rows: List[Dict[str, Any]],
    k: int,
    stratify_fields: Optional[List[str]] = None,
    rng: Optional[random.Random] = None,
) -> List[Dict[str, Any]]:
    """分层采样：按字段值分布均匀采样，保证多样性"""
    rng = rng or random.Random()
    if not rows or k <= 0:
        return []

    if stratify_fields is None:
        # 自动选择分层字段：优先选基数适中的文本/枚举类字段
        col_types = _infer_sampling_buckets(rows)
        candidates = [c for c, t in col_types.items()
                      if t == "text" and 1 < len(set(r.get(c) for r in rows[:500] if r.get(c))) < len(rows) * 0.5]
        stratify_fields = candidates[:3] if candidates else []

    if not stratify_fields:
        # 无法分层时降级为水库采样
        return _reservoir_sample(rows, k, rng)

    # 按分层字段构建分组
    groups: Dict[Tuple, List[Dict[str, Any]]] = {}
    for row in rows:
        key = tuple(str(row.get(f, ""))[:20] for f in stratify_fields)
        groups.setdefault(key, []).append(row)

    # 比例分配：每组样本数 = k * (组内行数 / 总行数)，最少1条
    total_rows = len(rows)
    result: List[Dict[str, Any]] = []
    for key, group_rows in groups.items():
        share = max(1, round(k * len(group_rows) / total_rows))
        # 组内使用均匀散布保证多样性
        indices = _get_spread_indices(len(group_rows), min(share, len(group_rows)))
        for idx in indices:
            result.append(group_rows[idx])

    # 如果总数超过k，随机删除多余行
    if len(result) > k:
        excess = len(result) - k
        remove_indices = rng.sample(range(len(result)), excess)
        result = [r for i, r in enumerate(result) if i not in remove_indices]

    return result


def advanced_sample(
    rows: List[Dict[str, Any]],
    config: SamplingConfig
) -> List[Dict[str, Any]]:
    """
    高级数据采样入口。
    目标：采样后的数据要具有多样性（different types, different values）。

    策略说明：
    - spread（默认）：均匀散布，保证头尾数据都能覆盖
    - stratified：按字段值分布分层采样，适合有明显分类的数据（可用 stratify_fields 指定分层字段）
    - reservoir：水库采样，适合行数未知或极大的表
    - random：纯随机，适合无特殊要求的场景
    - first_n：简单前N条，最快但可能丢失尾部特征

    ``config.seed`` 给定时，random / reservoir / stratified 三种随机策略可复现（同一份数据
    得到同一批样本）；spread / first_n 本身确定性，与种子无关。
    """
    total = len(rows)
    if total == 0:
        return []
    k = min(config.sample_size, total)

    if total <= k:
        return list(rows)

    strategy = config.strategy
    rng = random.Random(config.seed)

    if strategy == SamplingStrategy.FIRST_N:
        return list(rows[:k])

    elif strategy == SamplingStrategy.RANDOM:
        return rng.sample(rows, k)

    elif strategy == SamplingStrategy.SPREAD:
        indices = _get_spread_indices(total, k)
        return [rows[i] for i in indices]

    elif strategy == SamplingStrategy.STRATIFIED:
        return _stratified_sample(rows, k, config.stratify_fields, rng)

    elif strategy == SamplingStrategy.RESERVOIR:
        return _reservoir_sample(rows, k, rng)

    # 默认降级为均匀散布
    indices = _get_spread_indices(total, k)
    return [rows[i] for i in indices]
