"""OpenAI-compatible LLM client using centralized model capability resolution."""
import httpx
from typing import List, Optional, Dict, Any, AsyncIterator
from utils.llm.base import BaseLLMClient, LLMConfig, LLMResponse, Message
from app.log_config import get_logger
from services.ai_runtime.litellm_config import prepare_litellm_environment
from services.ai_runtime.reasoning import build_reasoning_request_options
from services.ai_runtime.reasoning_chat_openai import iterate_with_model_wait_logging
import json

prepare_litellm_environment()

logger = get_logger(__name__)


def _object_value(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(key, default)
    return getattr(value, key, default)


def _object_dict(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return model_dump()
    return {}


_THINKING_PARAM_KEYS = {
    "enable_thinking",
    "thinking",
    "think",
    "reasoning",
    "reasoning_effort",
    "reasoning_budget",
    "reasoning_budget_tokens",
}


_RUNTIME_REQUEST_PARAM_KEYS = {
    "response_format",
    "top_p",
    "stop",
}

_INTERNAL_CONFIG_PARAM_KEYS = {
    "api_endpoint",
    "api_key",
    "api_mode",
    "base_url",
    "context_length_k",
    "context_tokens",
    "context_window",
    "context_window_k",
    "context_window_tokens",
    "input_token_limit",
    "max_iterations",
    "max_input_tokens",
    "max_output_tokens",
    "max_retries",
    "model_id",
    "output_token_limit",
    "parallel_tool_calls",
    "provider",
    "provider_extra",
    "recursion_limit",
    "reasoning_enabled",
    "scene",
    "stream_usage",
    "timeout",
    "timeout_seconds",
    "tool_choice_mode",
    "vendor",
}


def _runtime_request_params(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    return {
        key: kwargs[key]
        for key in _RUNTIME_REQUEST_PARAM_KEYS
        if key in kwargs and kwargs[key] is not None
    }


def _responses_text_format(response_format: Dict[str, Any]) -> Dict[str, Any]:
    """Convert Chat Completions response_format into Responses text.format."""
    if response_format.get("type") != "json_schema":
        return dict(response_format)

    json_schema = response_format.get("json_schema")
    if not isinstance(json_schema, dict):
        return {"type": "json_schema"}
    return {"type": "json_schema", **json_schema}


def _responses_tools(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Flatten Chat Completions function tools for the Responses API."""
    converted: List[Dict[str, Any]] = []
    for tool in tools:
        function = tool.get("function")
        if tool.get("type") == "function" and isinstance(function, dict):
            converted.append({"type": "function", **function})
        else:
            converted.append(dict(tool))
    return converted


def _extract_responses_text(payload: Dict[str, Any]) -> str:
    """Read text from either SDK-style output_text or raw Responses output items."""
    output_text = payload.get("output_text")
    if isinstance(output_text, str):
        return output_text

    parts: List[str] = []
    for item in payload.get("output") or []:
        if not isinstance(item, dict):
            continue
        for content in item.get("content") or []:
            if not isinstance(content, dict):
                continue
            content_type = content.get("type")
            if content_type == "output_text":
                text = content.get("text")
            elif content_type == "refusal":
                text = content.get("refusal")
            else:
                continue
            if isinstance(text, str):
                parts.append(text)
    return "".join(parts)


def _raise_for_responses_failure(payload: Dict[str, Any]) -> None:
    status = str(payload.get("status") or "").strip().lower()
    error = payload.get("error")
    is_failure = bool(status and status != "completed") or bool(error)
    if not is_failure:
        return

    if isinstance(error, dict):
        detail = error.get("message") or error.get("code")
    else:
        detail = error
    if not detail:
        incomplete = payload.get("incomplete_details")
        if isinstance(incomplete, dict):
            detail = incomplete.get("reason") or incomplete.get("message")
        elif incomplete:
            detail = incomplete
    if not detail:
        detail = payload.get("message") or status or "unknown error"
    raise Exception(f"Responses API {status or 'failed'}: {detail}")


def _apply_reasoning_payload(
    payload: Dict[str, Any],
    *,
    model_name: str,
    base_url: str,
    configured_effort: Any,
) -> None:
    """Apply only reasoning parameters supported by the configured model family."""
    payload.pop("reasoning", None)
    payload.pop("reasoning_effort", None)
    payload.pop("think", None)
    payload.pop("enable_thinking", None)
    payload.pop("thinking", None)
    options = build_reasoning_request_options(
        model_name=model_name,
        base_url=base_url,
        configured_effort=configured_effort,
    )
    if options.omit_sampling_parameters:
        payload.pop("temperature", None)
        payload.pop("top_p", None)
    payload.update(options.chat_top_level)
    payload.update(options.extra_body)


class GenericOpenAICompatClient(BaseLLMClient):
    """通用 OpenAI 兼容客户端

    使用方式：
    1. 系统设置中配置 base_url / model_name / api_key
    2. 运行时统一使用 OpenAI-compatible 请求协议
    """

    def __init__(self, config: LLMConfig):
        super().__init__(config)
        self._raw_endpoint = config.api_endpoint.rstrip("/") if config.api_endpoint else "http://localhost:8000"
        self._base_url = self._normalize_base_url(config.api_endpoint)
        self._models_url = self._build_models_url(self._raw_endpoint)
        self._chat_url = self._build_chat_url(self._raw_endpoint)
        self._responses_url = self._build_responses_url(self._raw_endpoint)
        self._embeddings_url = self._build_embeddings_url(self._raw_endpoint)
        self._api_key = config.api_key
        self._timeout = config.timeout

    @staticmethod
    def _normalize_base_url(api_endpoint: Optional[str]) -> str:
        """兼容根地址、/v1 地址和完整 API 路径。"""
        base_url = api_endpoint.rstrip("/") if api_endpoint else "http://localhost:8000"
        for suffix in ("/chat/completions", "/embeddings", "/models"):
            if base_url.endswith(suffix):
                base_url = base_url[: -len(suffix)]
                break
        if base_url.endswith("/v1"):
            return base_url[:-3]
        return base_url

    @classmethod
    def _build_models_url(cls, api_endpoint: str) -> str:
        normalized = cls._normalize_base_url(api_endpoint)
        return f"{normalized}/v1/models"

    @staticmethod
    def _build_chat_url(api_endpoint: str) -> str:
        endpoint = api_endpoint.rstrip("/")
        if endpoint.endswith("/chat/completions"):
            return endpoint
        if endpoint.endswith("/v1"):
            return f"{endpoint}/chat/completions"
        return f"{endpoint}/v1/chat/completions"

    @staticmethod
    def _build_embeddings_url(api_endpoint: str) -> str:
        endpoint = api_endpoint.rstrip("/")
        if "/services/embeddings/" in endpoint:
            return endpoint
        if endpoint.endswith("/embeddings"):
            return endpoint
        if endpoint.endswith("/v1"):
            return f"{endpoint}/embeddings"
        return f"{endpoint}/v1/embeddings"

    @staticmethod
    def _build_responses_url(api_endpoint: str) -> str:
        endpoint = api_endpoint.rstrip("/")
        if endpoint.endswith("/responses"):
            return endpoint
        if endpoint.endswith("/chat/completions"):
            return f"{endpoint[: -len('/chat/completions')]}/responses"
        if endpoint.endswith("/v1"):
            return f"{endpoint}/responses"
        return f"{endpoint}/v1/responses"

    def _uses_responses_api(self) -> bool:
        return str(self.config.extra_params.get("api_mode") or "").strip().lower() == "responses"

    def _litellm_completion_kwargs(
        self,
        *,
        temperature: Optional[float],
        max_tokens: int,
        stream: bool,
        runtime_kwargs: Dict[str, Any],
    ) -> Dict[str, Any]:
        from app.schemas.ai_runtime_events import RuntimeLLMConfig
        from services.ai_runtime.litellm_config import build_completion_litellm_kwargs

        scene = str(self.config.extra_params.get("scene") or "default")
        explicit_profile = self.config.extra_params.get("compatibility_profile")
        explicit_provider = self.config.provider
        if not explicit_profile and str(explicit_provider or "").strip().lower() in {
            "",
            "configured",
            "custom",
            "openai_compat",
            "openai-compatible",
            "openai_compatible",
            "private",
        }:
            explicit_provider = None
        runtime_config = RuntimeLLMConfig.from_db_config(
            {
                "provider": explicit_provider,
                "model_name": self.config.model_name,
                "base_url": self._raw_endpoint,
                "api_key": self._api_key,
                "config": self.config.extra_params,
            },
            scene=scene,
            overrides={
                "temperature": temperature,
                "max_output_tokens": max_tokens,
                "timeout_seconds": self._timeout,
                "stream_usage": bool(
                    runtime_kwargs.get("stream_usage")
                    or self.config.extra_params.get("stream_usage")
                ),
            },
        )
        retries = int(self.config.extra_params.get("max_retries", 1) or 0)
        payload = build_completion_litellm_kwargs(runtime_config, max_retries=retries)
        payload["stream"] = stream

        for key in _RUNTIME_REQUEST_PARAM_KEYS:
            if runtime_kwargs.get(key) is not None:
                payload[key] = runtime_kwargs[key]
        if runtime_kwargs.get("tools"):
            payload["tools"] = runtime_kwargs["tools"]
        if runtime_kwargs.get("tool_choice") is not None:
            payload["tool_choice"] = runtime_kwargs["tool_choice"]
        return payload

    def _safe_provider_params(self, *, excluded: set[str] | None = None) -> Dict[str, Any]:
        blocked = {
            "model",
            "messages",
            "input",
            "max_tokens",
            "temperature",
            "stream",
            *_INTERNAL_CONFIG_PARAM_KEYS,
            *_THINKING_PARAM_KEYS,
        }
        blocked.update(excluded or set())
        configured = dict(self.config.extra_params or {})
        provider_extra = configured.get("provider_extra")
        if isinstance(provider_extra, dict):
            configured.update(provider_extra)
        return {
            key: value
            for key, value in configured.items()
            if key not in blocked and value is not None
        }

    @staticmethod
    def _is_native_text_embedding_service_endpoint(api_endpoint: str) -> bool:
        return "/services/embeddings/" in (api_endpoint or "")

    def _build_embedding_payload(self, embed_model: str, texts: List[str]) -> Dict[str, Any]:
        if self._is_native_text_embedding_service_endpoint(self._embeddings_url):
            return {"model": embed_model, "input": {"texts": texts}}
        return {"model": embed_model, "input": texts if len(texts) != 1 else texts[0]}

    @staticmethod
    def _extract_embeddings(payload: Dict[str, Any]) -> List[List[float]]:
        data = payload.get("data")
        if isinstance(data, list):
            return [
                item.get("embedding")
                for item in data
                if isinstance(item, dict) and isinstance(item.get("embedding"), list)
            ]

        output = payload.get("output")
        if isinstance(output, dict):
            embeddings = output.get("embeddings")
            if isinstance(embeddings, list):
                return [
                    item.get("embedding")
                    for item in embeddings
                    if isinstance(item, dict) and isinstance(item.get("embedding"), list)
                ]
        return []

    async def initialize(self):
        """检查服务可用性"""
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.get(self._models_url)
                if response.status_code == 200:
                    models = response.json().get("data", [])
                    logger.info(f"OpenAI-compatible API connected. Available models: {[m.get('id') for m in models[:5]]}")
                return True
        except Exception as e:
            logger.warning(f"OpenAI-compatible API not available: {e}")
            return False

    async def chat(
        self,
        messages: List[Message],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        **kwargs
    ) -> LLMResponse:
        """发送对话请求"""
        temperature = temperature if temperature is not None else self.config.temperature
        max_tokens = max_tokens or self.config.max_tokens

        if self._uses_responses_api():
            return await self._chat_responses(
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                **kwargs,
            )

        import litellm

        payload = self._litellm_completion_kwargs(
            temperature=temperature,
            max_tokens=max_tokens,
            stream=False,
            runtime_kwargs=kwargs,
        )
        response = await litellm.acompletion(
            messages=[{"role": msg.role, "content": msg.content} for msg in messages],
            **payload,
        )
        choices = _object_value(response, "choices", []) or []
        message = _object_value(choices[0], "message", {}) if choices else {}
        usage = _object_value(response, "usage", {}) or {}
        return LLMResponse(
            content=str(_object_value(message, "content", "") or ""),
            model=str(_object_value(response, "model", self.config.model_name) or self.config.model_name),
            usage={
                "prompt_tokens": int(_object_value(usage, "prompt_tokens", 0) or 0),
                "completion_tokens": int(_object_value(usage, "completion_tokens", 0) or 0),
                "total_tokens": int(_object_value(usage, "total_tokens", 0) or 0),
            },
            raw_response=_object_dict(response),
        )

    async def _chat_responses(
        self,
        messages: List[Message],
        *,
        temperature: Optional[float],
        max_tokens: int,
        **kwargs: Any,
    ) -> LLMResponse:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        payload: Dict[str, Any] = {
            "model": self.config.model_name,
            "input": [{"role": msg.role, "content": msg.content} for msg in messages],
            "max_output_tokens": max_tokens,
        }
        payload.update(self._safe_provider_params(excluded={"response_format", "top_p", "stop"}))
        reasoning = build_reasoning_request_options(
            model_name=self.config.model_name,
            base_url=self._raw_endpoint,
            configured_effort=self.config.extra_params.get("reasoning_effort"),
        )
        if reasoning.responses_reasoning:
            payload["reasoning"] = reasoning.responses_reasoning
        if not reasoning.omit_sampling_parameters and temperature is not None:
            payload["temperature"] = temperature
        if not reasoning.omit_sampling_parameters and kwargs.get("top_p") is not None:
            payload["top_p"] = kwargs["top_p"]

        response_format = kwargs.get("response_format")
        if isinstance(response_format, dict):
            payload["text"] = {"format": _responses_text_format(response_format)}
        tools = kwargs.get("tools")
        if tools:
            payload["tools"] = _responses_tools(tools)
        if kwargs.get("tool_choice") is not None:
            payload["tool_choice"] = kwargs["tool_choice"]

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.post(self._responses_url, headers=headers, json=payload)
            if response.status_code != 200:
                raise Exception(f"API error: {response.status_code} - {response.text}")
            data = response.json()
        _raise_for_responses_failure(data)

        usage = data.get("usage") or {}
        return LLMResponse(
            content=_extract_responses_text(data),
            model=data.get("model") or self.config.model_name,
            usage={
                "prompt_tokens": usage.get("input_tokens", usage.get("prompt_tokens", 0)),
                "completion_tokens": usage.get("output_tokens", usage.get("completion_tokens", 0)),
                "total_tokens": usage.get("total_tokens", 0),
            },
            raw_response=data,
        )

    async def stream_chat(
        self,
        messages: List[Message],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        **kwargs
    ) -> AsyncIterator[str]:
        """流式对话"""
        async for event in self.stream_chat_events(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            **kwargs,
        ):
            if event.get("type") == "content_delta":
                content = event.get("content")
                if content:
                    yield content

    async def stream_chat_events(
        self,
        messages: List[Message],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        **kwargs
    ) -> AsyncIterator[Dict[str, Any]]:
        """流式对话事件。

        兼容 OpenAI-compatible 常见 SSE chunk：
        - delta.content 可能为 null，需要跳过
        - delta.tool_calls 会分片返回，需要按 index 聚合
        - usage 可能在最后一个 chunk 中返回
        """
        temperature = temperature if temperature is not None else self.config.temperature
        max_tokens = max_tokens or self.config.max_tokens

        if self._uses_responses_api():
            async for event in self._stream_responses_events(
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                **kwargs,
            ):
                yield event
            return

        import litellm

        payload = self._litellm_completion_kwargs(
            temperature=temperature,
            max_tokens=max_tokens,
            stream=True,
            runtime_kwargs=kwargs,
        )
        stream = await litellm.acompletion(
            messages=[{"role": msg.role, "content": msg.content} for msg in messages],
            **payload,
        )
        tool_buffers: Dict[int, Dict[str, Any]] = {}
        wait_log_interval = float(
            self.config.extra_params.get("model_wait_log_interval_seconds", 15.0) or 15.0
        )
        async for chunk in iterate_with_model_wait_logging(
            stream,
            wait_log_interval_seconds=wait_log_interval,
        ):
            usage = _object_value(chunk, "usage")
            if usage:
                yield {"type": "usage", "usage": _object_dict(usage) or usage}
            choices = _object_value(chunk, "choices", []) or []
            if not choices:
                continue
            choice = choices[0]
            delta = _object_value(choice, "delta", {}) or {}
            content = _object_value(delta, "content")
            if content:
                yield {"type": "content_delta", "content": content}
            reasoning = (
                _object_value(delta, "reasoning_content")
                or _object_value(delta, "reasoning")
            )
            if reasoning:
                yield {"type": "reasoning_delta", "content": reasoning}
            for tool_call in _object_value(delta, "tool_calls", []) or []:
                index = int(_object_value(tool_call, "index", 0) or 0)
                buf = tool_buffers.setdefault(
                    index,
                    {
                        "index": index,
                        "tool_call_id": None,
                        "type": "function",
                        "name": "",
                        "arguments": "",
                    },
                )
                tool_id = _object_value(tool_call, "id")
                tool_type = _object_value(tool_call, "type")
                function_delta = _object_value(tool_call, "function", {}) or {}
                if tool_id:
                    buf["tool_call_id"] = tool_id
                if tool_type:
                    buf["type"] = tool_type
                name = _object_value(function_delta, "name")
                arguments = _object_value(function_delta, "arguments")
                if name:
                    buf["name"] = name
                if arguments:
                    buf["arguments"] += arguments
                yield {**buf, "type": "tool_call_delta"}
            if _object_value(choice, "finish_reason") == "tool_calls":
                for buf in sorted(tool_buffers.values(), key=lambda item: item["index"]):
                    yield {**buf, "type": "tool_call_finished"}

    async def _stream_responses_events(
        self,
        messages: List[Message],
        *,
        temperature: Optional[float],
        max_tokens: int,
        **kwargs: Any,
    ) -> AsyncIterator[Dict[str, Any]]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        payload: Dict[str, Any] = {
            "model": self.config.model_name,
            "input": [{"role": msg.role, "content": msg.content} for msg in messages],
            "max_output_tokens": max_tokens,
            "stream": True,
        }
        payload.update(self._safe_provider_params(excluded={"response_format", "top_p", "stop"}))
        reasoning = build_reasoning_request_options(
            model_name=self.config.model_name,
            base_url=self._raw_endpoint,
            configured_effort=self.config.extra_params.get("reasoning_effort"),
        )
        if reasoning.responses_reasoning:
            payload["reasoning"] = reasoning.responses_reasoning
        if not reasoning.omit_sampling_parameters and temperature is not None:
            payload["temperature"] = temperature
        if not reasoning.omit_sampling_parameters and kwargs.get("top_p") is not None:
            payload["top_p"] = kwargs["top_p"]
        if isinstance(kwargs.get("response_format"), dict):
            payload["text"] = {"format": _responses_text_format(kwargs["response_format"])}
        if kwargs.get("tools"):
            payload["tools"] = _responses_tools(kwargs["tools"])
        if kwargs.get("tool_choice") is not None:
            payload["tool_choice"] = kwargs["tool_choice"]

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            async with client.stream("POST", self._responses_url, headers=headers, json=payload) as response:
                if response.status_code != 200:
                    body = await response.aread()
                    raise Exception(
                        f"API error: {response.status_code} - {body.decode(errors='replace')[:1000]}"
                    )
                async for line in response.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    raw = line[6:]
                    if raw == "[DONE]":
                        break
                    try:
                        event = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    event_type = event.get("type")
                    if event_type in {"error", "response.failed", "response.incomplete"}:
                        failure = event.get("response") or event
                        if not isinstance(failure, dict):
                            failure = {"status": "failed", "message": str(failure)}
                        elif not failure.get("status"):
                            failure = {
                                **failure,
                                "status": "incomplete"
                                if event_type == "response.incomplete"
                                else "failed",
                            }
                        _raise_for_responses_failure(failure)
                    if event_type in {
                        "response.output_text.delta",
                        "response.refusal.delta",
                    } and event.get("delta"):
                        yield {"type": "content_delta", "content": event["delta"]}
                    elif event_type in {
                        "response.reasoning_text.delta",
                        "response.reasoning_summary_text.delta",
                    } and event.get("delta"):
                        yield {"type": "reasoning_delta", "content": event["delta"]}
                    elif event_type == "response.output_item.done":
                        item = event.get("item") or {}
                        if item.get("type") == "function_call":
                            yield {
                                "type": "tool_call_finished",
                                "tool_call_id": item.get("call_id") or item.get("id"),
                                "name": item.get("name", ""),
                                "arguments": item.get("arguments", ""),
                            }
                    elif event_type == "response.completed":
                        usage = (event.get("response") or {}).get("usage") or event.get("usage")
                        if usage:
                            yield {"type": "usage", "usage": usage}

    async def embed(
        self,
        texts: List[str],
        model: Optional[str] = None,
        **kwargs
    ) -> List[List[float]]:
        """生成嵌入向量"""
        embed_model = model or self.config.model_name

        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        embeddings = []
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            for text in texts:
                try:
                    response = await client.post(
                        self._embeddings_url,
                        headers=headers,
                        json=self._build_embedding_payload(embed_model, [text])
                    )

                    if response.status_code == 200:
                        data = response.json()
                        extracted = self._extract_embeddings(data)
                        embeddings.append(extracted[0] if extracted else [])
                    else:
                        logger.warning(f"Embedding API error: {response.status_code}")
                        embeddings.append([])
                except Exception as e:
                    logger.error(f"Embedding failed: {e}")
                    embeddings.append([])

        return embeddings

    async def close(self):
        """关闭客户端"""
        pass
