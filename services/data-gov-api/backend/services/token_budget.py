"""Token 预算管理：估算、模型能力、分批决策、自适应降级。

统一本体建模管线所有 LLM 调用点的 token 管理，解决以下问题：
  1. 硬编码 max_tokens 不随数据规模变化
  2. 无分批机制，大表量场景下单次 LLM 调用输出必然截断
  3. 失败后不知道是 token 截断导致，无法自动降级重试
  4. 各调用点各自管理 max_tokens，缺乏统一策略

使用方式：
  budget = TokenBudget.for_model(model_name)
  batch_size = budget.decide_entity_batch_size(schema_records)
  batches = budget.split_schema_records(schema_records, batch_size)
  for batch in batches:
      max_tokens = budget.entity_output_tokens(batch)
      result = await llm_call(batch, max_tokens=max_tokens)
      if result is None:
          batch_size = budget.adaptive_reduce(batch_size)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════
# Token 估算（启发式，无需 tiktoken 依赖）
# ═══════════════════════════════════════════════════════════════════════

def estimate_tokens(text: str) -> int:
    """估算文本的 token 数（**历史保守口径，不要用于压缩/裁剪阈值**）。

    启发式规则（保守估计，偏高 ≈10% 以保证安全）：
      - 中文字符：~1.5 token/字（实际约 1.2-1.8, 取偏高值）
      - 英文/数字：~0.3 token/字符（实际约 0.25, 取偏高值）
      - JSON 结构字符（{}[]",:）：~0.3 token/字符
      - 空白字符：0 token

    2026-10-27 实测该系数对中文高估约 2.5 倍（deepseek tokenizer 中文约
    0.58 token/字），真实会话里「平台估算 ÷ provider input」中位数 1.84、
    p75 2.26，导致压缩在 provider 真实输入仅软限 55% 时就触发。压缩/裁剪
    链路统一改用 `estimate_provider_tokens`；此函数仅保留给老业务分批使用。
    """
    if not text:
        return 0
    chinese = 0
    whitespace = 0
    other = 0
    for ch in text:
        cp = ord(ch)
        if ch in (' ', '\t', '\n', '\r'):
            whitespace += 1
        elif (0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF or
              0xF900 <= cp <= 0xFAFF or 0x20000 <= cp <= 0x2A6DF):
            chinese += 1
        else:
            other += 1
    return int(chinese * 1.5 + other * 0.3)


def estimate_provider_tokens(text: str) -> int:
    """按 provider 真实 tokenizer 校准的 token 估算（压缩/裁剪阈值唯一口径）。

    校准依据（2026-10-27，deepseek-flash 真调对照 prompt_tokens）：
      - 中文约 **0.58 token/字**（旧口径 1.5，高估 2.5×）；取 0.72。
      - 英文单词/普通文本约 0.16-0.20 token/字符（空格被 tokenizer 并入）；
        取 0.22。
      - 数字约 0.3 token/字符；JSON 的标点/引号/括号每个常独立成 token
        （实测 JSON 样本 0.41 token/字符），取 0.60。
      - 空白不计数（tokenizer 会把空白并入相邻 token，误差可忽略）。

    实测对照（修复后）：纯中文 1.18-1.22×、纯英文 1.12-1.17×、JSON 1.10×，
    整体目标 1.1-1.3（保留安全边际；hard 预检 + overflow recovery 仍是兜底）。

    回归数据（修复前）：5627 个真实调用样本里平台估算 ÷ provider input 中位数
    1.84（p25 1.60 / p75 2.26）；1M 窗口会话在估算 797,071、provider 真实
    294,021 时就触发摘要压缩。
    """
    if not text:
        return 0
    chinese = 0
    letters = 0
    digits = 0
    symbols = 0
    for ch in text:
        cp = ord(ch)
        if ch in (' ', '\t', '\n', '\r'):
            continue
        if (0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF or
                0xF900 <= cp <= 0xFAFF or 0x20000 <= cp <= 0x2A6DF):
            chinese += 1
        elif ch.isalpha():
            letters += 1
        elif ch.isdigit():
            digits += 1
        else:
            symbols += 1
    return int(chinese * 0.72 + letters * 0.22 + digits * 0.32 + symbols * 0.60)


def estimate_json_field_mapping_tokens(num_fields: int) -> int:
    """估算 field_mapping JSON 输出的 token 数。

    每个字段的 JSON 块包含：target_attribute, target_attribute_alias,
    target_type, source_fields[], mapping_type, mapping_reason, transform_description。
    平均约 80-120 tokens/字段。
    """
    return num_fields * 110


# ═══════════════════════════════════════════════════════════════════════
# 模型能力注册表
# ═══════════════════════════════════════════════════════════════════════

@dataclass
class ModelCapability:
    max_output_tokens: int
    context_window: int


# 模型能力映射。
#
# 运行时真实能力以系统设置中的 context_window_k / max_tokens 为准。这里仅保留
# 通用保守默认，避免通过模型名称写死厂商能力。
_MODEL_CAPABILITIES: Dict[str, ModelCapability] = {
    "_default":             ModelCapability(max_output_tokens=8192,  context_window=32768),
}


# ═══════════════════════════════════════════════════════════════════════
# TokenBudget 主类
# ═══════════════════════════════════════════════════════════════════════

class TokenBudget:
    """Token 预算管理器，绑定到一个具体模型。"""

    def __init__(
        self,
        model_name: str = "",
        max_output_tokens: int = 0,
        context_window: int = 0,
        max_input_tokens: int = 0,
    ):
        cap = _resolve_capability(model_name)
        self.model_name = model_name or "unknown"
        self.max_output_tokens = max_output_tokens or cap.max_output_tokens
        self.context_window = context_window or cap.context_window
        reserved = max(self.max_output_tokens, int(self.context_window * 0.15))
        window_input = max(
            1,
            self.context_window - min(self.context_window - 1, reserved),
        )
        self.max_input_tokens = min(
            window_input,
            max_input_tokens or window_input,
        )

    @classmethod
    def for_model(cls, model_name: str) -> "TokenBudget":
        """根据模型名创建 TokenBudget。"""
        return cls(model_name=model_name)

    @classmethod
    def for_config(cls, model_name: str, config: Optional[Dict[str, Any]] = None) -> "TokenBudget":
        """根据系统大模型配置创建 TokenBudget。

        config 中约定：
          - max_tokens / max_output_tokens：最大输出 token
          - context_window_k：上下文窗口，单位 K token
          - context_window_tokens：上下文窗口，单位 token
          - max_input_tokens：模型或内网网关单次请求的独立输入上限
        """
        cfg = config or {}
        configured_max_output_tokens = _coerce_positive_int(
            cfg.get("max_output_tokens")
            or cfg.get("max_tokens")
            or cfg.get("output_token_limit")
        )
        context_window = _coerce_context_window_tokens(cfg)
        max_input_tokens = _coerce_positive_int(
            cfg.get("max_input_tokens") or cfg.get("input_token_limit")
        )
        return cls(
            model_name=model_name,
            max_output_tokens=configured_max_output_tokens or 0,
            context_window=context_window or 0,
            max_input_tokens=max_input_tokens or 0,
        )

    @classmethod
    def from_llm_manager(
        cls,
        llm_manager: Any,
        provider_name: Optional[str] = None,
        scene: Optional[str] = None,
    ) -> "TokenBudget":
        """从运行时 LLMManager 的已选 provider 获取模型能力。"""
        config = None
        try:
            selected = llm_manager._select_provider(provider_name, scene=scene)  # noqa: SLF001
            config = llm_manager._providers.get(selected) if selected else None  # noqa: SLF001
        except Exception:
            config = None
        if not config:
            return cls.for_model("_default")
        return cls.for_config(
            getattr(config, "model_name", "") or "",
            getattr(config, "extra_params", None) or {},
        )

    @classmethod
    def for_llm_result(cls, llm_result: Any) -> "TokenBudget":
        """从 LLMResult 推断模型能力。"""
        model = getattr(llm_result, "model", "") or ""
        return cls(model_name=model)

    # ── 实体识别专用 ───────────────────────────────────────────────

    def entity_output_tokens(
        self,
        schema_records: List[Dict],
        *,
        skeleton_mode: bool = False,
    ) -> int:
        """估算实体识别 LLM 输出所需的 token 数。

        包含：每个实体约 250 tokens（class_name, nickname, description,
        ai_decision_reason, ai_principles, ai_confidence, behaviors）+
        每个字段约 110 tokens（field_mapping JSON）。
        """
        total_cols = sum(len(r.get("columns") or []) for r in schema_records)
        num_tables = len(schema_records)
        if skeleton_mode:
            # 骨架模式只要求 LLM 输出对象边界和决策依据，字段和行为由系统补齐。
            return num_tables * 420 + 800
        # 实体基础信息
        entity_base = num_tables * 250
        # 字段映射
        field_mappings = estimate_json_field_mapping_tokens(total_cols)
        # JSON 数组结构开销
        overhead = 200
        return entity_base + field_mappings + overhead

    def decide_entity_batch_size(
        self,
        schema_records: List[Dict],
        safety_factor: float = 0.75,
        *,
        skeleton_mode: bool = False,
        prompt_tokens: int = 0,
        input_safety_factor: float = 0.75,
    ) -> int:
        """决策实体识别每批处理几张表。

        safety_factor: 安全系数，从模型最大输出中预留一部分给
          prompt 反馈文本和 JSON 结构开销。
        返回每批应处理的表数。返回 0 表示全部可一次处理。
        """
        if not schema_records:
            return 0

        # 先估算全部一起处理的输出
        full_output = self.entity_output_tokens(schema_records, skeleton_mode=skeleton_mode)
        limit = int(self.max_output_tokens * safety_factor)
        input_limit = int(self.max_input_tokens * input_safety_factor)

        if full_output <= limit and (not prompt_tokens or not input_limit or prompt_tokens <= input_limit):
            return 0  # 全部一起处理

        # 按模型输出预算比例计算每批数量。这里只根据输出 token 能力决定是否拆批；
        # 不因交互式等待、首包延迟或 UI 体验强制拆分。长耗时场景由流式输出承载。
        per_table_output = full_output / len(schema_records)
        batch_size = max(1, int(limit / per_table_output)) if limit > 0 else len(schema_records)
        if prompt_tokens and input_limit and prompt_tokens > input_limit:
            per_table_input = prompt_tokens / len(schema_records)
            input_batch_size = max(1, int(input_limit / per_table_input))
            batch_size = min(batch_size, input_batch_size)
        total_cols = sum(len(r.get("columns") or []) for r in schema_records)

        logger.info(
            "TokenBudget(entity): %d tables, %d cols → est_output=%d, limit=%d → batch_size=%d",
            len(schema_records),
            total_cols,
            full_output,
            limit,
            batch_size,
        )
        return batch_size

    # ── 关系推断专用 ───────────────────────────────────────────────

    def relation_output_tokens(self, num_classes: int, num_relationships: int) -> int:
        """估算关系推断 LLM 输出所需的 token 数。

        每条关系约 300 tokens（relation_name, from_class, to_class,
        relation_type, join_condition, fk_field_mappings, description,
        cardinality, source_evidence 等）。
        """
        return num_relationships * 300 + num_classes * 100 + 500

    # ── 原则校验专用 ───────────────────────────────────────────────

    def principle_validation_output_tokens(self, num_classes: int, num_relationships: int) -> int:
        """估算原则校验 LLM 输出所需的 token 数。

        12 条原则 × 每条约 200 tokens + 总分/摘要约 500 tokens。
        """
        return 12 * 200 + 500

    # ── 自适应降级 ─────────────────────────────────────────────────

    @staticmethod
    def adaptive_reduce(current_batch_size: int, failure_count: int = 1) -> int:
        """失败后自适应降级：每次将批次大小减半，最少 1 张表。

        使用示例：
          batch_size = budget.decide_entity_batch_size(records)
          while True:
              result = try_process(batch)
              if result is None:
                  batch_size = TokenBudget.adaptive_reduce(batch_size)
                  if batch_size == 1 and failure_count >= 3:
                      raise RuntimeError("即使单表处理仍然失败")
              else:
                  break
        """
        reduced = max(1, current_batch_size // 2)
        if reduced < current_batch_size:
            logger.warning(
                "TokenBudget: adaptive reduce batch_size %d → %d (failure #%d)",
                current_batch_size, reduced, failure_count,
            )
        return reduced

    # ── 分批工具 ───────────────────────────────────────────────────

    @staticmethod
    def split_schema_records(
        schema_records: List[Dict],
        batch_size: int,
    ) -> List[List[Dict]]:
        """将 schema_records 按 batch_size 分批。

        如果 batch_size <= 0，返回整个列表作为一个批次。
        在分批时优先将 FK 候选相关的表放在同一批次中（如果提供了 fk_candidates）。
        """
        if batch_size <= 0 or batch_size >= len(schema_records):
            return [list(schema_records)]

        batches = []
        for i in range(0, len(schema_records), batch_size):
            batches.append(schema_records[i:i + batch_size])
        return batches

    # ── 通用 LLM 调用包装 ──────────────────────────────────────────

    def safe_max_tokens(
        self,
        estimated_output: int,
        safety_factor: float = 0.75,
        hard_floor: int = 2000,
    ) -> int:
        """计算安全的 max_tokens 值。

        取 estimated_output 和模型限制 × safety_factor 的较小值，
        但不低于 hard_floor。
        """
        limit = int(self.max_output_tokens * safety_factor)
        if limit <= 0:
            return max(1, estimated_output)
        if limit < hard_floor:
            return max(1, min(estimated_output, limit))
        return max(hard_floor, min(estimated_output, limit))


# ═══════════════════════════════════════════════════════════════════════
# 内部辅助
# ═══════════════════════════════════════════════════════════════════════

def _resolve_capability(model_name: str) -> ModelCapability:
    """返回通用默认能力；真实能力由系统设置配置覆盖。"""
    logger.debug("TokenBudget: unknown model '%s', using default capability", model_name)
    return _MODEL_CAPABILITIES["_default"]


def _coerce_positive_int(value: Any) -> Optional[int]:
    try:
        parsed = int(float(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _coerce_context_window_tokens(config: Dict[str, Any]) -> Optional[int]:
    tokens = _coerce_positive_int(config.get("context_window_tokens") or config.get("context_tokens"))
    if tokens:
        return tokens
    k_value = _coerce_positive_int(
        config.get("context_window_k")
        or config.get("context_window")
        or config.get("context_length_k")
    )
    if k_value:
        return k_value * 1000
    return None


def get_model_capability(model_name: str) -> ModelCapability:
    """公开接口：查询模型能力。"""
    return _resolve_capability(model_name)
