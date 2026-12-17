"""Independent high-quality code generation agent for ontology Functions."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from typing import Any

from services.ai_runtime.prompt_assets import load_builtin_prompt
from services.model_gateway import ModelGateway


_CODE_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def _default_prompt_loader() -> str:
    return str(load_builtin_prompt("ontology_function_codegen.generate")["system_prompt"])


def _json_object(content: Any) -> dict[str, Any]:
    text = str(content or "").strip()
    text = _CODE_FENCE.sub("", text).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end >= start:
        text = text[start : end + 1]
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError("代码生成模型没有返回 JSON 对象")
    return payload


class FunctionCodeGenerationAgent:
    """A non-conversational, default-model code generation worker.

    It has no ToolGateway access and no database write authority.  The worker
    that invokes it owns persistence, validation, and publication gates.
    """

    def __init__(
        self,
        *,
        gateway: ModelGateway,
        prompt_loader: Callable[[], str] | None = None,
    ) -> None:
        self.gateway = gateway
        self.prompt_loader = prompt_loader or _default_prompt_loader

    async def generate(self, request: Mapping[str, Any]) -> dict[str, Any]:
        payload = dict(request or {})
        response = await self.gateway.invoke_text(
            system_prompt=self.prompt_loader(),
            user_prompt=json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str),
            model_scene="default",
            max_tokens=12_000,
            temperature=0.1,
            metadata={
                "task": "ontology_function_code_generation",
                "agent_role": "function_codegen",
                "scene": "ontology_function_code_generation",
                "project_id": payload.get("project_id"),
                "ontology_id": (payload.get("ontology") or {}).get("ontology_id")
                if isinstance(payload.get("ontology"), Mapping)
                else payload.get("ontology_id"),
                "function_key": (payload.get("function") or {}).get("function_key")
                if isinstance(payload.get("function"), Mapping)
                else payload.get("function_key"),
            },
        )
        generated = _json_object(response.content)
        source_code = str(generated.get("source_code") or "").strip()
        if not source_code:
            raise ValueError("代码生成模型未返回 source_code")
        dependencies = generated.get("dependency_spec")
        if not isinstance(dependencies, list):
            dependencies = []
        test_inputs = generated.get("test_inputs")
        if not isinstance(test_inputs, list):
            test_inputs = []
        raw = getattr(response, "raw", None)
        return {
            "source_code": source_code,
            "dependency_spec": dependencies,
            "change_summary": str(generated.get("change_summary") or "AI 生成 Function 代码").strip(),
            "test_inputs": [item for item in test_inputs if isinstance(item, dict)][:3],
            "model": {
                "provider": str(getattr(raw, "provider", "") or ""),
                "model": str(getattr(raw, "model", "") or ""),
                "requested_scene": "default",
                "resolved_scene": str(getattr(raw, "resolved_scene", "default") or "default"),
            },
        }


__all__ = ["FunctionCodeGenerationAgent"]
