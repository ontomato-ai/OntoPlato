"""LLM structuring execution shared by every publication target."""

from __future__ import annotations

import asyncio
import json
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import uuid4

import httpx

from app.config import settings
from app.llm_structuring_cache import LLMStructuringCacheKey, LLMStructuringCacheRepository


_RETRY_CATEGORIES = frozenset({
    "model_error",
    "timeout",
    "invalid_json",
    "validation_error",
})


class LLMStructuringConfigurationError(RuntimeError):
    """模型配置或路由错误，继续逐行重试没有意义。"""


class LLMStructuringValidationError(ValueError):
    """A model response failed the persisted output contract."""

    def __init__(
        self,
        *,
        field_errors: dict[str, list[str]] | None = None,
        global_errors: list[str] | None = None,
    ) -> None:
        self.field_errors = {
            str(field): [str(item) for item in errors if str(item).strip()]
            for field, errors in (field_errors or {}).items()
            if str(field).strip() and errors
        }
        self.global_errors = [
            str(item) for item in (global_errors or []) if str(item).strip()
        ]
        messages = [
            *self.global_errors,
            *(
                message
                for errors in self.field_errors.values()
                for message in errors
            ),
        ]
        super().__init__("；".join(messages) or "LLM 结构化结果未通过输出契约校验")


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


_MISSING_FIELD = object()


def _field_value(row: dict[str, Any], *, table: str, field: str, driver_table: str) -> Any:
    qualified = f"{table}.{field}" if table else None
    if qualified and qualified in row:
        return row[qualified]
    if qualified:
        matches = [value for key, value in row.items() if str(key).casefold() == qualified.casefold()]
        if len(matches) == 1:
            return matches[0]
    if table and table.casefold() != driver_table.casefold():
        raise ValueError(f"未提供来源 {qualified} 的限定输入，请先按业务键关联材料")
    if field in row:
        return row[field]
    matches = [value for key, value in row.items() if str(key).casefold() == field.casefold()]
    return matches[0] if len(matches) == 1 else _MISSING_FIELD


def build_input_payload(row: dict[str, Any], step: dict[str, Any], *, driver_table: str = "",
                        datasource_id: int | None = None) -> dict[str, Any]:
    fields: list[dict[str, Any]] = []
    missing: list[str] = []
    for raw_ref in step.get("input_refs") or []:
        if not isinstance(raw_ref, dict):
            continue
        table = str(raw_ref.get("table") or "").strip()
        field = str(raw_ref.get("field") or "").strip()
        if datasource_id is not None and raw_ref.get("datasource_id") not in (None, "", datasource_id, str(datasource_id)):
            raise ValueError("逐行抽取不能从当前驱动行取得其他数据源的字段，请使用已归集的材料")
        value = _field_value(row, table=table, field=field, driver_table=driver_table)
        if value is _MISSING_FIELD:
            missing.append(".".join(item for item in (table, field) if item))
        else:
            fields.append({"table": table, "field": field, "value": value})
    if missing:
        raise ValueError("LLM 结构化输入字段不存在：" + "、".join(missing))
    if not fields:
        raise ValueError("LLM 结构化步骤没有可执行 input_refs")

    def render(value: Any) -> str:
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False, default=str)
        return "" if value is None else str(value)

    combined_text = "\n".join(render(item["value"]) for item in fields).strip()
    # 源文本为空不是错误：交给调用方按「没有可抽取的信息 → 输出空值」处理
    # （用户口径 2026-09-21：数据本身有问题不该阻断 Dry Run，也不该让同步整行失败）。
    max_chars = int(_as_dict(step.get("extraction_policy")).get("max_input_chars") or 0)
    if max_chars > 0 and len(combined_text) > max_chars:
        combined_text = combined_text[:max_chars]
        for item in fields:
            if isinstance(item.get("value"), str) and len(item["value"]) > max_chars:
                item["value"] = item["value"][:max_chars]
    return {"fields": fields, "combined_text": combined_text}


def _normalize_value(value: Any, field: dict[str, Any], attribute: str) -> Any:
    if field.get("value_schema") and value is not None:
        from .extraction_value_contract import value_paths
        list(value_paths(value, field["value_schema"]))
        return value
    if value in (None, ""):
        return value
    field_type = str(field.get("type") or "string").strip().lower().split("(", 1)[0]
    if field_type in {"string", "varchar", "text", "char", "enum"}:
        return str(value)
    if field_type in {"boolean", "bool"}:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in {0, 1}:
            return bool(value)
        normalized = str(value).strip().casefold()
        if normalized in {"true", "1", "yes", "y", "是", "有"}:
            return True
        if normalized in {"false", "0", "no", "n", "否", "无"}:
            return False
        raise ValueError(f"{attribute} 必须是布尔值")
    if field_type in {"integer", "int", "long", "bigint"}:
        try:
            number = Decimal(str(value).strip())
        except InvalidOperation as exc:
            raise ValueError(f"{attribute} 必须是整数") from exc
        if number != number.to_integral_value():
            raise ValueError(f"{attribute} 必须是整数")
        return int(number)
    if field_type in {"number", "numeric", "decimal", "float", "double"}:
        try:
            return Decimal(str(value).strip())
        except InvalidOperation as exc:
            raise ValueError(f"{attribute} 必须是数值") from exc
    if field_type in {"array", "list"}:
        if isinstance(value, list):
            return value
        if isinstance(value, tuple):
            return list(value)
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                try:
                    parsed = json.loads(text)
                except json.JSONDecodeError:
                    parsed = None
                if isinstance(parsed, list):
                    return parsed
            items = [
                item.strip()
                for item in text.replace("，", ",").replace("；", ";").replace("\n", ";").split(";")
                for item in item.split(",")
                if item.strip()
            ]
            if items:
                return items
        raise ValueError(f"{attribute} 必须是数组")
    if field_type in {"object", "json"}:
        if isinstance(value, dict):
            return value
        raise ValueError(f"{attribute} 必须是对象")
    return value


def _has_effective_value(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, dict):
        return any(_has_effective_value(item) for item in value.values())
    if isinstance(value, (list, tuple, set)):
        return any(_has_effective_value(item) for item in value)
    return True


def _retry_on(step: dict[str, Any]) -> set[str]:
    raw = _as_dict(step.get("retry_policy")).get("retry_on")
    if raw is None:
        return set(_RETRY_CATEGORIES)
    if not isinstance(raw, list):
        raise ValueError("LLM 结构化 retry_policy.retry_on 必须是数组")
    categories = {str(item).strip().lower() for item in raw if str(item).strip()}
    unsupported = sorted(categories - _RETRY_CATEGORIES)
    if unsupported:
        raise ValueError(
            "LLM 结构化 retry_policy.retry_on 包含不支持的错误类型："
            + "、".join(unsupported)
        )
    return categories


def _retry_category(exc: Exception) -> str | None:
    chain: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None and current not in chain:
        chain.append(current)
        current = current.__cause__ or current.__context__
    message = " ".join(str(item) for item in chain).casefold()
    if any(isinstance(item, httpx.TimeoutException) for item in chain):
        return "timeout"
    if "timeout" in message or "超时" in message:
        return "timeout"
    for item in chain:
        if isinstance(item, httpx.HTTPStatusError) and item.response is not None:
            status_code = item.response.status_code
            if 400 <= status_code < 500 and status_code not in {408, 429}:
                return None
    if isinstance(exc, LLMStructuringValidationError):
        return "validation_error"
    if any(marker in message for marker in ("invalid json", "不是合法 json", "非 json")):
        return "invalid_json"
    if isinstance(exc, ValueError):
        return "validation_error"
    return "model_error"


def llm_structuring_error_category(exc: Exception) -> str:
    return _retry_category(exc) or "non_retryable"


def _merge_generated_attempts(
    previous: dict[str, Any] | None,
    current: dict[str, Any],
    array_fields: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    if not previous:
        return dict(current)
    merged = {**previous, **current}
    for key in ("value", "evidence"):
        values = dict(_as_dict(previous.get(key)))
        for field, value in _as_dict(current.get(key)).items():
            if key == "value" and field in array_fields and isinstance(value, list):
                values[field] = value
                continue
            if key == "value" and field in array_fields and isinstance(values.get(field), list) and value is None:
                continue
            if _has_effective_value(value) or field not in values or not _has_effective_value(values[field]):
                values[field] = value
        merged[key] = values
    previous_usage = _as_dict(previous.get("usage"))
    current_usage = _as_dict(current.get("usage"))
    if previous_usage or current_usage:
        usage = {**previous_usage, **current_usage}
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            if key in previous_usage or key in current_usage:
                usage[key] = int(previous_usage.get(key) or 0) + int(
                    current_usage.get(key) or 0
                )
        merged["usage"] = usage
    return merged


def validate_structured_result(
    generated: dict[str, Any],
    step: dict[str, Any],
) -> dict[str, Any]:
    allowed = {"value", "evidence", "usage", "model_audit"}
    unexpected_top = sorted(set(generated) - allowed)
    if unexpected_top:
        raise LLMStructuringValidationError(
            global_errors=["模型结构化结果包含非标准字段：" + "、".join(unexpected_top)]
        )
    values = generated.get("value")
    evidence = generated.get("evidence")
    if not isinstance(values, dict):
        raise LLMStructuringValidationError(global_errors=["模型结构化结果缺少 canonical value 对象"])
    if not isinstance(evidence, dict):
        raise LLMStructuringValidationError(global_errors=["模型结构化结果缺少 canonical evidence 对象"])
    contract = _as_dict(step.get("output_contract"))
    fields = contract.get("fields")
    if not isinstance(fields, list) or not fields:
        raise ValueError("LLM 结构化 output_contract.fields 不是规范数组")
    attributes = {
        str(field.get("attribute") or "").strip()
        for field in fields
        if isinstance(field, dict) and str(field.get("attribute") or "").strip()
    }
    global_errors: list[str] = []
    field_errors: dict[str, list[str]] = {}
    for name, payload in (("value", values), ("evidence", evidence)):
        unexpected = sorted(set(payload) - attributes)
        if unexpected:
            global_errors.append(f"{name} 包含契约外字段：{', '.join(unexpected)}")
    normalized_values: dict[str, Any] = {}
    for raw_field in fields:
        if not isinstance(raw_field, dict):
            global_errors.append("output_contract.fields 包含无效字段")
            continue
        attribute = str(raw_field.get("attribute") or "").strip()
        if not attribute:
            global_errors.append("output_contract.fields 缺少 attribute")
            continue
        value = values.get(attribute)
        collection = isinstance(value, list) and raw_field.get("type") in ("array", "list")
        if bool(raw_field.get("required")) and not (collection or _has_effective_value(value)):
            field_errors.setdefault(attribute, []).append(f"{attribute} 必填但模型未返回")
            continue
        try:
            normalized = _normalize_value(value, raw_field, attribute)
        except ValueError as exc:
            field_errors.setdefault(attribute, []).append(str(exc))
            continue
        enum_values = raw_field.get("enum_values") or []
        if _has_effective_value(normalized) and enum_values and normalized not in enum_values:
            field_errors.setdefault(attribute, []).append(f"{attribute} 枚举值越界")
            continue
        if (
            raw_field.get("evidence_required")
            and (collection or _has_effective_value(normalized))
            and not _has_effective_value(evidence.get(attribute))
        ):
            field_errors.setdefault(attribute, []).append(f"{attribute} 缺少证据片段")
            continue
        if attribute in values:
            normalized_values[attribute] = normalized
    # An explicit null for every optional field is a valid finding. Missing keys,
    # empty objects and blank strings do not establish that the model answered.
    explicit_optional_nulls = attributes and set(values) == attributes and all(
        not field.get("required") and values.get(field["attribute"]) is None
        for field in fields if isinstance(field, dict) and field.get("attribute")
    )
    explicit_arrays = any(isinstance(normalized_values.get(f.get("attribute")), list)
                          and f.get("type") in ("array", "list") for f in fields if isinstance(f, dict))
    if not any(_has_effective_value(value) for value in normalized_values.values()) and not explicit_optional_nulls and not explicit_arrays:
        global_errors.append("模型未返回任何有效字段")
    if global_errors or field_errors:
        raise LLMStructuringValidationError(
            field_errors=field_errors,
            global_errors=global_errors,
        )
    return {"values": normalized_values, "field_errors": {}, "fallback_applied": False}


class LLMStructuringGatewayClient:
    def __init__(
        self,
        *,
        base_url: str,
        service_token: str,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = str(base_url or "").rstrip("/")
        self.service_token = str(service_token or "")
        self.http_client = http_client

    async def invoke(
        self,
        *,
        project_id: int,
        prompt_payload: dict[str, Any],
        max_tokens: int,
        temperature: float,
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        if not self.base_url:
            raise RuntimeError("MAIN_BACKEND_API_BASE 未配置")
        if not self.service_token:
            raise RuntimeError("DATA_SYNC_INTERNAL_TOKEN 未配置")
        owns_client = self.http_client is None
        client = self.http_client or httpx.AsyncClient(timeout=180.0, follow_redirects=False)
        try:
            response = await client.post(
                f"{self.base_url}/ai/quick-tasks/internal/data-sync/llm-structuring",
                json={
                    "project_id": int(project_id),
                    "prompt_payload": prompt_payload,
                    "max_tokens": max(100, min(4000, int(max_tokens))),
                    "temperature": max(0, min(1, float(temperature))),
                    "metadata": dict(metadata or {}),
                },
                headers={"X-Data-Sync-Token": self.service_token},
            )
            if response.status_code in {401, 403}:
                raise LLMStructuringConfigurationError("主服务拒绝 LLM 结构化调用：DATA_SYNC_INTERNAL_TOKEN 不一致")
            if response.status_code >= 400:
                try:
                    error_payload = response.json()
                except Exception:
                    error_payload = {}
                detail = (
                    error_payload.get("detail")
                    or error_payload.get("message")
                    or error_payload.get("error")
                ) if isinstance(error_payload, dict) else None
                if isinstance(detail, dict):
                    detail = detail.get("message") or detail.get("code") or detail
                if 'model_not_found' in str(detail or '').lower():
                    raise LLMStructuringConfigurationError(
                        "AI 结构化映射无法执行：当前模型不可用（model_not_found），请检查大模型配置和网关渠道。"
                    )
                raise RuntimeError(
                    f"主服务模型网关调用失败（HTTP {response.status_code}）："
                    f"{detail or response.reason_phrase}"
                )
            payload = response.json()
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(data, dict) or not isinstance(data.get("structured_result"), dict):
                raise ValueError("主服务模型网关缺少 canonical structured_result")
            generated = dict(data["structured_result"])
            generated["usage"] = dict(data.get("usage") or {})
            generated["model_audit"] = dict(data.get("model_audit") or {})
            return generated
        finally:
            if owns_client:
                await client.aclose()


class LLMStructuringRunner:
    def __init__(
        self,
        *,
        cache_repository: Any,
        gateway_client: Any,
        min_concurrency: int = 1,
        max_concurrency: int = 4,
    ) -> None:
        self.cache_repository = cache_repository
        self.gateway_client = gateway_client
        self.owner = f"pipeline-llm-{uuid4().hex}"
        self.min_concurrency = max(1, min(16, int(min_concurrency)))
        self.max_concurrency = max(
            self.min_concurrency,
            min(16, int(max_concurrency)),
        )
        self.current_concurrency = self.max_concurrency
        self.semaphore = asyncio.Semaphore(self.current_concurrency)
        self._rule_semaphores: dict[tuple[int | str, int], asyncio.Semaphore] = {}
        self._configuration_error: str | None = None

    def configure(self, *, total_rows: int | None) -> int:
        rows = max(0, int(total_rows or 0))
        if total_rows is None:
            suggested = self.max_concurrency
        elif rows <= 1:
            suggested = 1
        elif rows < 10:
            suggested = 2
        elif rows < 50:
            suggested = 4
        elif rows < 200:
            suggested = 6
        else:
            suggested = 8
        if total_rows is None:
            selected = suggested
        elif rows <= 1:
            selected = 1
        else:
            selected = max(
                self.min_concurrency,
                min(self.max_concurrency, suggested, rows),
            )
        self.current_concurrency = selected
        self.semaphore = asyncio.Semaphore(selected)
        self._rule_semaphores.clear()
        return selected

    def _rule_semaphore(self, group: Any, step: dict[str, Any]) -> asyncio.Semaphore | None:
        policy = _as_dict(step.get("rate_limit_policy"))
        try:
            limit = int(policy.get("max_concurrency") or 0)
        except (TypeError, ValueError):
            limit = 0
        if limit <= 0:
            return None
        normalized = max(1, min(16, limit))
        # 样本接口为每行创建组对象，通过请求内标识共享同一规则节点的并发额度。
        key = (getattr(group, "rate_limit_group", None) or id(group), normalized)
        semaphore = self._rule_semaphores.get(key)
        if semaphore is None:
            semaphore = asyncio.Semaphore(normalized)
            self._rule_semaphores[key] = semaphore
        return semaphore

    async def _invoke_gateway(
        self,
        *,
        group: Any,
        step: dict[str, Any],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        async def invoke() -> dict[str, Any]:
            async with self.semaphore:
                if self._configuration_error:
                    raise LLMStructuringConfigurationError(self._configuration_error)
                try:
                    return await self.gateway_client.invoke(**payload)
                except LLMStructuringConfigurationError as exc:
                    self._configuration_error = str(exc)
                    raise

        rule_semaphore = self._rule_semaphore(group, step)
        if rule_semaphore is None:
            return await invoke()
        # 单条规则的排队样本不提前占用共享额度。
        async with rule_semaphore:
            return await invoke()

    async def _claim(self, key: LLMStructuringCacheKey, *, force_refresh: bool = False):
        delay = 0.1
        while True:
            claim = self.cache_repository.claim(
                key,
                owner=self.owner,
                force_refresh=force_refresh,
            )
            if claim.state != "busy":
                return claim
            # Another target is already generating this inference. Recheck its
            # lease; timeout alone is no reason to launch a duplicate model call.
            force_refresh = False
            await asyncio.sleep(delay)
            delay = min(2.0, delay * 2)

    def persist_summary(
        self,
        *,
        batch_id: int | None,
        project_id: int,
        summary: dict[str, Any],
    ) -> None:
        self.cache_repository.save_run_summary(
            batch_id=batch_id,
            project_id=project_id,
            summary=summary,
        )

    async def _renew_claim(self, key, stats):
        while True:
            await asyncio.sleep(60)
            try:
                self.cache_repository.renew_claim(key, owner=self.owner)
            except Exception:
                stats["cache_errors"] += 1

    async def run(
        self,
        *,
        project_id: int,
        datasource_id: int,
        table_name: str,
        row_index: int,
        row: dict[str, Any],
        group: Any,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        step = dict(group.execution_step)
        call_stats: dict[str, Any] = {
            "attempts": 0,
            "retries": 0,
            "transient_failures": 0,
            "cache_hits": 0,
            "cache_misses": 0,
            "cache_errors": 0,
            "cache_invalidations": 0,
            "generated_rows": 0,
            "saved_llm_calls": 0,
        }
        input_payload = build_input_payload(row, step, driver_table=table_name, datasource_id=datasource_id)
        if not str(input_payload.get("combined_text") or "").strip():
            # 空输入（源文本为空）没有什么可抽取：如实产出 canonical 空结果——不调用模型、
            # 不算失败、不写缓存。Dry Run 侧因此把该行判为「通过（空值）」而不是「失败」，
            # 真实同步也不会为这种行整批失败（2026-09-21 用户口径：数据本身的问题不阻断）。
            return {
                "values": {},
                "generated": {"value": {}, "evidence": {}},
                "validation": {"status": "skipped", "reason": "empty_input", "values": {}},
                "cache_hit": False,
                "call_stats": {**call_stats, "empty_input_rows": 1},
            }
        dataset_key = f"{int(datasource_id)}:{table_name}_{group.entity_key}_objects_v1"
        cache_record = {
            **dict(row or {}),
            "_source_table": table_name,
            "_source_row_index": int(row_index),
        }
        cache_key = LLMStructuringCacheKey.build(
            project_id=int(project_id),
            datasource_id=int(datasource_id),
            dataset_key=dataset_key,
            record=cache_record,
            row_index=int(row_index),
            rule=step,
            input_payload=input_payload,
            runtime_fingerprint=step.get("cache_runtime_fingerprint"),
        )
        claim = None
        try:
            claim = await self._claim(cache_key, force_refresh=force_refresh)
        except Exception:
            call_stats["cache_errors"] += 1
        if claim is not None and claim.state == "hit":
            try:
                validation = validate_structured_result(claim.generated, step)
            except ValueError:
                call_stats["cache_invalidations"] += 1
                try:
                    claim = await self._claim(cache_key, force_refresh=True)
                except Exception:
                    call_stats["cache_errors"] += 1
                    claim = None
            else:
                call_stats["cache_hits"] = 1
                call_stats["saved_llm_calls"] = 1
                return {
                    "values": validation["values"],
                    "generated": claim.generated,
                    "validation": validation,
                    "cache_hit": True,
                    "call_stats": call_stats,
                }
        if claim is not None and claim.state != "claimed":
            raise RuntimeError("LLM 结构化缓存未取得可执行占用")
        call_stats["cache_misses"] = 1

        extraction_policy = _as_dict(step.get("extraction_policy"))
        retry_policy = _as_dict(step.get("retry_policy"))
        max_attempts = max(1, min(5, int(retry_policy.get("max_attempts") or 2)))
        backoff_seconds = max(0, float(retry_policy.get("backoff_seconds") or 0))
        retry_on = _retry_on(step)
        base_prompt_payload = {
            "input": input_payload,
            "output_contract": step.get("output_contract"),
            "extraction_policy": extraction_policy,
            "runtime_contract": step.get("runtime_contract") or {},
        }
        last_error: Exception | None = None
        previous_generated: dict[str, Any] | None = None
        renewal = (asyncio.create_task(self._renew_claim(cache_key, call_stats))
                   if claim and hasattr(self.cache_repository, "renew_claim") else None)
        try:
            for attempt in range(1, max_attempts + 1):
                call_stats["attempts"] = attempt
                generated_attempt: dict[str, Any] | None = None
                generated: dict[str, Any] | None = None
                prompt_payload = dict(base_prompt_payload)
                if previous_generated is not None:
                    field_errors = (
                        last_error.field_errors
                        if isinstance(last_error, LLMStructuringValidationError)
                        else {}
                    )
                    prompt_payload["retry_context"] = {
                        "attempt": attempt,
                        "previous_result": previous_generated,
                        "field_errors": field_errors,
                        "previous_error": str(last_error or ""),
                    }
                try:
                    generated_attempt = await self._invoke_gateway(
                        group=group,
                        step=step,
                        payload={
                            "project_id": int(project_id),
                            "prompt_payload": prompt_payload,
                            "max_tokens": int(extraction_policy.get("max_output_tokens") or 1200),
                            "temperature": float(extraction_policy.get("temperature") or 0),
                            "metadata": {
                                "scene": "data_sync_llm_structuring",
                                "node_name": step.get("node_key"),
                                "datasource_id": int(datasource_id),
                                "table_name": table_name,
                                "row_index": int(row_index),
                                "attempt": attempt,
                            },
                        },
                    )
                    generated = _merge_generated_attempts(
                        previous_generated,
                        generated_attempt,
                        frozenset(f['attribute'] for f in step['output_contract']['fields'] if f.get('type') in ('array','list')),
                    )
                    validation = validate_structured_result(generated, step)
                    if claim is not None:
                        try:
                            self.cache_repository.save_success(
                                cache_key,
                                owner=self.owner,
                                generated=generated,
                                validation=validation,
                            )
                        except Exception:
                            call_stats["cache_errors"] += 1
                            try:
                                self.cache_repository.release_claim(cache_key, owner=self.owner)
                            except Exception:
                                call_stats["cache_errors"] += 1
                    call_stats["retries"] = max(0, attempt - 1)
                    call_stats["generated_rows"] = 1
                    usage = _as_dict(generated.get("usage"))
                    call_stats["prompt_tokens"] = int(usage.get("prompt_tokens") or 0)
                    call_stats["completion_tokens"] = int(usage.get("completion_tokens") or 0)
                    call_stats["total_tokens"] = int(usage.get("total_tokens") or 0) or (
                        call_stats["prompt_tokens"] + call_stats["completion_tokens"]
                    )
                    call_stats["model_audit"] = _as_dict(generated.get("model_audit"))
                    return {
                        "values": validation["values"],
                        "generated": generated,
                        "validation": validation,
                        "cache_hit": False,
                        "call_stats": call_stats,
                    }
                except LLMStructuringConfigurationError:
                    raise
                except Exception as exc:
                    last_error = exc
                    if generated is not None:
                        previous_generated = dict(generated)
                    elif generated_attempt is not None:
                        previous_generated = dict(generated_attempt)
                    category = _retry_category(exc)
                    if category in {"model_error", "timeout"}:
                        call_stats["transient_failures"] += 1
                    if category not in retry_on or attempt >= max_attempts:
                        call_stats["retries"] = max(0, attempt - 1)
                        setattr(exc, "call_stats", dict(call_stats))
                        raise
                    if attempt < max_attempts and backoff_seconds:
                        await asyncio.sleep(backoff_seconds * attempt)
            raise RuntimeError(f"LLM 结构化抽取失败：{last_error}") from last_error
        except (Exception, asyncio.CancelledError):
            if claim is not None:
                try:
                    self.cache_repository.release_claim(cache_key, owner=self.owner)
                except Exception:
                    call_stats["cache_errors"] += 1
            raise
        finally:
            if renewal:
                renewal.cancel()
                await asyncio.gather(renewal, return_exceptions=True)


def build_llm_structuring_runner(connection_factory: Any) -> LLMStructuringRunner:
    from app.runtime_config import get_int_or_none

    return LLMStructuringRunner(
        cache_repository=LLMStructuringCacheRepository(connection_factory),
        gateway_client=LLMStructuringGatewayClient(
            base_url=settings.MAIN_BACKEND_API_BASE,
            service_token=settings.DATA_SYNC_INTERNAL_TOKEN,
        ),
        min_concurrency=settings.LLM_STRUCTURING_AUTO_MIN_CONCURRENCY,
        # 运行时可调（性能调度），未下发时使用 settings 基线。
        max_concurrency=int(
            get_int_or_none("llm_structuring_auto_max_concurrency")
            or settings.LLM_STRUCTURING_AUTO_MAX_CONCURRENCY
        ),
    )


__all__ = [
    "LLMStructuringGatewayClient",
    "LLMStructuringRunner",
    "LLMStructuringValidationError",
    "build_input_payload",
    "build_llm_structuring_runner",
    "llm_structuring_error_category",
    "validate_structured_result",
]
