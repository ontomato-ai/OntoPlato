"""迁移包凭据策略：连接器声明、Provider 快照及保守词表取并集。"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from services.ontology_package.credentials import (
    CREDENTIAL_PLACEHOLDER,
    CredentialSafetyError,
    collect_credential_paths,
    get_by_path,
)


def declared_credential_fields(config: Any, connector_fields: Iterable[str] = ()) -> set[str]:
    """从快照事实取任意字段名，不依赖全局 Provider 目录或厂商名。"""
    declared = set(connector_fields)
    snapshot = config.get("provider_definition_snapshot") if isinstance(config, Mapping) else None
    if isinstance(snapshot, Mapping):
        schema = snapshot.get("form_schema")
        fields = schema.get("fields", []) if isinstance(schema, Mapping) else []
        for item in fields if isinstance(fields, list) else []:
            if isinstance(item, Mapping) and (item.get("secret") is True or item.get("write_only") is True):
                key = item.get("key")
                if isinstance(key, str) and key.strip():
                    declared.add(key.strip())
    return declared


def verify_redacted_credentials(config: Any, paths: Iterable[str], *, declared_fields: Iterable[str] = ()) -> None:
    """独立复核原路径与策略扫描结果，不允许漏替换后继续产包。"""
    required = set(paths) | set(collect_credential_paths(config, declared_fields=declared_fields))
    if any(get_by_path(config, path) != CREDENTIAL_PLACEHOLDER for path in required):
        raise CredentialSafetyError("凭据脱敏校验失败，已中止导出")
