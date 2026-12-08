"""Immutable governed Prompt asset providers and run-safe snapshots."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from threading import RLock
from types import MappingProxyType
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

from .asset_contracts import AssetManifestError, AssetRef
from .asset_manifest import (
    canonical_text_digest,
    load_prompt_package,
    split_sectioned_prompt_body,
)


_TEMPLATE_VARIABLE = re.compile(
    r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*\}\}"
)
_SUPPORTED_RENDERERS = frozenset({"sectioned-markdown/v1", "plain-system/v1"})
_SOURCE_SCOPE_PRIORITY = {
    "builtin": 10,
    "plugin": 20,
    "system_published": 30,
    "project_published": 40,
}


class AssetConflictError(AssetManifestError):
    """Raised when two providers claim one Prompt key without replacement metadata."""


class PromptAssetNotFoundError(AssetManifestError):
    """Raised when a snapshot does not contain the requested logical Prompt key."""


class PromptAssetRenderError(AssetManifestError):
    """Raised when a governed Prompt cannot be rendered with its declared variables."""


@dataclass(frozen=True, slots=True)
class PromptVariableContract:
    """Manifest-declared required and optional template variables."""

    required: tuple[str, ...]
    optional: tuple[str, ...]

    @classmethod
    def from_manifest(cls, raw: Mapping[str, Any]) -> "PromptVariableContract":
        return cls(
            required=tuple(str(value) for value in raw.get("required", [])),
            optional=tuple(str(value) for value in raw.get("optional", [])),
        )

    def model_dump(self) -> dict[str, list[str]]:
        return {"required": list(self.required), "optional": list(self.optional)}


@dataclass(frozen=True, slots=True)
class PromptAssetDescriptor:
    """Logical Prompt metadata without a physical source path in its public contract."""

    ref: AssetRef
    domain: str
    renderer: str
    content_digest: str
    variables: PromptVariableContract
    source_scope: str
    package: str
    replaces: AssetRef | None
    _source_path: Path
    name: str = ""
    description: str = ""
    legacy_selection: Mapping[str, Any] = field(default_factory=dict)

    @property
    def prompt_key(self) -> str:
        return self.ref.asset_key

    def index_record(self) -> dict[str, Any]:
        record: dict[str, Any] = {
            "asset_ref": self.ref.model_dump(),
            "content_digest": self.content_digest,
            "domain": self.domain,
            "package": self.package,
            "renderer": self.renderer,
            "source_scope": self.source_scope,
            "variables": self.variables.model_dump(),
        }
        if self.replaces is not None:
            record["replaces"] = self.replaces.model_dump()
        if self.name:
            record["name"] = self.name
        if self.description:
            record["description"] = self.description
        if self.legacy_selection:
            record["legacy_selection"] = dict(self.legacy_selection)
        return record


@runtime_checkable
class PromptSourceProvider(Protocol):
    """Trusted source of deterministic Prompt asset descriptors and bytes."""

    provider_id: str
    source_scope: str
    priority: int
    provenance: Mapping[str, Any]

    def list_assets(self, project_id: int | None = None) -> list[PromptAssetDescriptor]:
        """List assets visible to the requested project scope."""

    def resolve(
        self, asset_key: str, revision: str | None = None
    ) -> PromptAssetDescriptor:
        """Resolve one logical asset without exposing a physical path."""

    def validate(self) -> None:
        """Validate all descriptors and their immutable source bytes."""

    def read_bytes(self, ref: AssetRef) -> bytes:
        """Read the bytes for one immutable logical asset reference."""

    def revision(self) -> str:
        """Return the deterministic provider catalog revision."""


class BuiltinPromptProvider:
    """Filesystem provider for explicitly declared Prompt package manifests."""

    def __init__(
        self,
        *,
        root: Path,
        provider_id: str,
        source_scope: str,
        descriptors: Sequence[PromptAssetDescriptor],
    ) -> None:
        self.root = Path(root).resolve()
        self.provider_id = provider_id
        self.source_scope = source_scope
        self.priority = _source_scope_priority(source_scope)
        self.provenance = MappingProxyType(
            {
                "provider_id": provider_id,
                "source_scope": source_scope,
                "kind": "filesystem_manifest",
                "package_root": self.root.name,
            }
        )
        # Manifest discovery is sorted by path, while entries inside each
        # manifest retain declaration order for explicit replacement chains.
        self._descriptors = tuple(descriptors)
        self._by_ref = {_ref_key(item.ref): item for item in self._descriptors}
        self._by_asset_key = {item.prompt_key: item for item in self._descriptors}
        self._revision = _canonical_json_digest(
            {
                "provider_id": self.provider_id,
                "source_scope": self.source_scope,
                "assets": [
                    item.index_record()
                    for item in sorted(
                        self._descriptors,
                        key=lambda value: (value.prompt_key, value.ref.revision),
                    )
                ],
            }
        )

    @classmethod
    def from_root(cls, root: str | Path) -> "BuiltinPromptProvider":
        root_path = Path(root).resolve()
        manifest_paths = _discover_manifest_paths(root_path)
        documents: list[tuple[Path, dict[str, Any]]] = [
            (path, load_prompt_package(path)) for path in manifest_paths
        ]
        provider_ids = {str(document["provider_id"]) for _, document in documents}
        source_scopes = {
            str(document.get("source_scope") or "builtin") for _, document in documents
        }
        if len(provider_ids) != 1:
            raise AssetManifestError(
                "一个 Prompt provider 根目录只能包含一个 provider_id："
                f"root={root_path} provider_ids={sorted(provider_ids)}"
            )
        if len(source_scopes) != 1:
            raise AssetManifestError(
                "一个 Prompt provider 根目录只能包含一个 source_scope："
                f"root={root_path} source_scopes={sorted(source_scopes)}"
            )

        provider_id = next(iter(provider_ids))
        source_scope = next(iter(source_scopes))
        descriptors: list[PromptAssetDescriptor] = []
        for manifest_path, document in documents:
            package = str(document["package"])
            for prompt in document["prompts"]:
                replacement = prompt.get("replaces")
                descriptors.append(
                    PromptAssetDescriptor(
                        ref=AssetRef(
                            provider_id=provider_id,
                            asset_key=str(prompt["prompt_key"]),
                            revision=str(prompt["content_digest"]),
                        ),
                        domain=str(prompt["domain"]),
                        renderer=str(prompt["renderer"]),
                        content_digest=str(prompt["content_digest"]),
                        variables=PromptVariableContract.from_manifest(
                            prompt["variables"]
                        ),
                        source_scope=source_scope,
                        package=package,
                        replaces=AssetRef(**replacement) if replacement else None,
                        _source_path=(
                            manifest_path.parent / str(prompt["path"])
                        ).resolve(),
                        name=str(prompt.get("name") or ""),
                        description=str(prompt.get("description") or ""),
                        legacy_selection=dict(prompt.get("legacy_selection") or {}),
                    )
                )

        return cls(
            root=root_path,
            provider_id=provider_id,
            source_scope=source_scope,
            descriptors=descriptors,
        )

    def list_assets(self, project_id: int | None = None) -> list[PromptAssetDescriptor]:
        if self.source_scope == "project_published" and project_id is None:
            raise AssetManifestError(
                f"project_published Prompt provider 缺少 project_id：{self.provider_id}"
            )
        return list(self._descriptors)

    def read_bytes(self, ref: AssetRef) -> bytes:
        descriptor = self._by_ref.get(_ref_key(ref))
        if descriptor is None:
            raise PromptAssetNotFoundError(
                f"Prompt asset 不属于 provider {self.provider_id}：{ref.model_dump()}"
            )
        try:
            content = descriptor._source_path.read_bytes()
        except OSError as exc:
            raise AssetManifestError(
                f"Prompt asset 读取失败：asset_ref={ref.model_dump()}"
            ) from exc
        actual_digest = canonical_text_digest(content)
        if actual_digest != descriptor.content_digest:
            raise AssetManifestError(
                "Prompt asset 内容已在 provider 构建后变化："
                f"asset_ref={ref.model_dump()} expected={descriptor.content_digest} "
                f"actual={actual_digest}"
            )
        return content

    def resolve(
        self, asset_key: str, revision: str | None = None
    ) -> PromptAssetDescriptor:
        key = str(asset_key or "").strip()
        descriptor = self._by_asset_key.get(key)
        if descriptor is None or (
            revision is not None and descriptor.ref.revision != str(revision)
        ):
            raise PromptAssetNotFoundError(
                "Prompt asset 不存在于 provider："
                f"provider_id={self.provider_id} asset_key={key} revision={revision}"
            )
        return descriptor

    def validate(self) -> None:
        seen_refs: set[tuple[str, str, str]] = set()
        for descriptor in self._descriptors:
            if descriptor.renderer not in _SUPPORTED_RENDERERS:
                raise AssetManifestError(
                    "不支持 Prompt renderer："
                    f"{descriptor.renderer} asset_ref={descriptor.ref.model_dump()}"
                )
            ref_key = _ref_key(descriptor.ref)
            if ref_key in seen_refs:
                raise AssetConflictError(
                    f"Prompt provider 存在重复 asset_ref：{descriptor.ref.model_dump()}"
                )
            seen_refs.add(ref_key)

    def revision(self) -> str:
        return self._revision


class PromptAssetSnapshot:
    """A run-safe Prompt catalog pinned to validated descriptor metadata and bytes."""

    def __init__(
        self,
        *,
        descriptors: Mapping[str, PromptAssetDescriptor],
        contents: Mapping[tuple[str, str, str], bytes],
        provider_records: Sequence[Mapping[str, str]],
        revision: str,
    ) -> None:
        self._descriptors = dict(descriptors)
        self._contents = dict(contents)
        self._provider_records = tuple(dict(record) for record in provider_records)
        self.revision = revision
        self._payload_cache: dict[tuple[str, str, str], dict[str, Any]] = {}
        self._cache_lock = RLock()

    @classmethod
    def build(
        cls,
        providers: Sequence[PromptSourceProvider],
        *,
        project_id: int | None = None,
    ) -> "PromptAssetSnapshot":
        descriptors: dict[str, PromptAssetDescriptor] = {}
        contents: dict[tuple[str, str, str], bytes] = {}
        provider_records: list[dict[str, str]] = []

        ordered_providers = sorted(
            providers,
            key=lambda provider: (
                _source_scope_priority(provider.source_scope),
                str(provider.provider_id),
                str(provider.revision()),
            ),
        )

        for provider in ordered_providers:
            source_scope = str(provider.source_scope)
            if source_scope not in _SOURCE_SCOPE_PRIORITY:
                raise AssetManifestError(
                    "Prompt provider source_scope 不受支持："
                    f"provider_id={provider.provider_id} source_scope={source_scope}"
                )
            validate = getattr(provider, "validate", None)
            if callable(validate):
                validate()
            provider_records.append(
                {
                    "provider_id": str(provider.provider_id),
                    "revision": str(provider.revision()),
                    "source_scope": source_scope,
                }
            )
            for descriptor in provider.list_assets(project_id):
                if descriptor.ref.provider_id != provider.provider_id:
                    raise AssetManifestError(
                        "Prompt descriptor provider_id 与 provider 不一致："
                        f"descriptor={descriptor.ref.provider_id} provider={provider.provider_id}"
                    )
                if descriptor.renderer not in _SUPPORTED_RENDERERS:
                    raise AssetManifestError(
                        f"不支持 Prompt renderer：{descriptor.renderer} asset_ref={descriptor.ref.model_dump()}"
                    )
                existing = descriptors.get(descriptor.prompt_key)
                if existing is not None:
                    if existing.source_scope == descriptor.source_scope:
                        if (
                            descriptor.ref.provider_id == existing.ref.provider_id
                            and descriptor.replaces == existing.ref
                        ):
                            # A single provider may publish an ordered revision
                            # chain in one manifest. Cross-provider same-scope
                            # collisions remain invalid.
                            pass
                        else:
                            raise AssetConflictError(
                                "Prompt key 在同一作用域重复声明："
                                f"prompt_key={descriptor.prompt_key} "
                                f"source_scope={descriptor.source_scope} "
                                f"existing={existing.ref.model_dump()} "
                                f"candidate={descriptor.ref.model_dump()}"
                            )
                    elif (
                        _source_scope_priority(descriptor.source_scope)
                        <= _source_scope_priority(existing.source_scope)
                        or descriptor.replaces != existing.ref
                    ):
                        raise AssetConflictError(
                            "Prompt key 由多个 provider 声明但没有显式替换关系："
                            f"prompt_key={descriptor.prompt_key} existing={existing.ref.model_dump()} "
                            f"candidate={descriptor.ref.model_dump()}"
                        )
                content = provider.read_bytes(descriptor.ref)
                actual_digest = canonical_text_digest(content)
                if (
                    actual_digest != descriptor.content_digest
                    or descriptor.ref.revision != actual_digest
                ):
                    raise AssetManifestError(
                        "Prompt descriptor revision 与内容 digest 不一致："
                        f"asset_ref={descriptor.ref.model_dump()} actual={actual_digest}"
                    )
                descriptors[descriptor.prompt_key] = descriptor
                contents[_ref_key(descriptor.ref)] = content

        provider_records = sorted(
            provider_records,
            key=lambda record: (
                _source_scope_priority(record["source_scope"]),
                record["provider_id"],
                record["revision"],
            ),
        )
        catalog = {
            "assets": [descriptors[key].index_record() for key in sorted(descriptors)],
            "providers": provider_records,
        }
        return cls(
            descriptors=descriptors,
            contents=contents,
            provider_records=provider_records,
            revision=_canonical_json_digest(catalog),
        )

    @classmethod
    def from_index_document(cls, document: Mapping[str, Any]) -> "PromptAssetSnapshot":
        """Restore a snapshot solely from one immutable published index."""

        if str(document.get("schema_version") or "") != "1":
            raise AssetManifestError("Prompt 资产索引 schema_version 不受支持")
        raw_assets = document.get("assets")
        raw_providers = document.get("providers")
        raw_contents = document.get("contents")
        if not isinstance(raw_assets, list) or not isinstance(raw_providers, list):
            raise AssetManifestError("Prompt 资产索引缺少 assets/providers")
        if not isinstance(raw_contents, Mapping):
            raise AssetManifestError("Prompt 资产索引缺少不可变 contents")

        provider_records: list[dict[str, str]] = []
        for raw_provider in raw_providers:
            if not isinstance(raw_provider, Mapping):
                raise AssetManifestError("Prompt 资产索引 provider 必须是对象")
            provider_id = str(raw_provider.get("provider_id") or "").strip()
            source_scope = str(raw_provider.get("source_scope") or "").strip()
            revision = str(raw_provider.get("revision") or "").strip()
            if (
                not provider_id
                or not revision
                or source_scope not in _SOURCE_SCOPE_PRIORITY
            ):
                raise AssetManifestError(
                    "Prompt 资产索引 provider 非法："
                    f"provider_id={provider_id!r} source_scope={source_scope!r} "
                    f"revision={revision!r}"
                )
            provider_records.append(
                {
                    "provider_id": provider_id,
                    "revision": revision,
                    "source_scope": source_scope,
                }
            )
        provider_records.sort(
            key=lambda record: (
                _source_scope_priority(record["source_scope"]),
                record["provider_id"],
                record["revision"],
            )
        )

        descriptors: dict[str, PromptAssetDescriptor] = {}
        contents: dict[tuple[str, str, str], bytes] = {}
        for raw_asset in raw_assets:
            if not isinstance(raw_asset, Mapping):
                raise AssetManifestError("Prompt 资产索引 asset 必须是对象")
            raw_ref = raw_asset.get("asset_ref")
            raw_variables = raw_asset.get("variables")
            if not isinstance(raw_ref, Mapping) or not isinstance(
                raw_variables, Mapping
            ):
                raise AssetManifestError(
                    "Prompt 资产索引 asset 缺少 asset_ref/variables"
                )
            try:
                ref = AssetRef(**dict(raw_ref))
            except Exception as exc:
                raise AssetManifestError(
                    f"Prompt 资产索引 asset_ref 非法：{raw_ref}"
                ) from exc
            prompt_key = ref.asset_key
            if prompt_key in descriptors:
                raise AssetConflictError(
                    f"Prompt 资产索引重复 prompt_key：{prompt_key}"
                )
            content_digest = str(raw_asset.get("content_digest") or "")
            if ref.revision != content_digest:
                raise AssetManifestError(
                    "Prompt 资产索引 asset_ref revision 与 content_digest 不一致："
                    f"asset_ref={ref.model_dump()} digest={content_digest}"
                )
            encoded = raw_contents.get(prompt_key)
            if not isinstance(encoded, str):
                raise AssetManifestError(
                    f"Prompt 资产索引缺少正文：prompt_key={prompt_key}"
                )
            try:
                content = base64.b64decode(encoded.encode("ascii"), validate=True)
            except (UnicodeEncodeError, binascii.Error, ValueError) as exc:
                raise AssetManifestError(
                    f"Prompt 资产索引正文编码非法：prompt_key={prompt_key}"
                ) from exc
            actual_digest = canonical_text_digest(content)
            if actual_digest != content_digest:
                raise AssetManifestError(
                    "Prompt 资产索引正文 digest 不一致："
                    f"prompt_key={prompt_key} expected={content_digest} "
                    f"actual={actual_digest}"
                )
            raw_replaces = raw_asset.get("replaces")
            if raw_replaces is not None and not isinstance(raw_replaces, Mapping):
                raise AssetManifestError(
                    f"Prompt 资产索引 replaces 非法：prompt_key={prompt_key}"
                )
            descriptor = PromptAssetDescriptor(
                ref=ref,
                domain=str(raw_asset.get("domain") or ""),
                renderer=str(raw_asset.get("renderer") or ""),
                content_digest=content_digest,
                variables=PromptVariableContract.from_manifest(raw_variables),
                source_scope=str(raw_asset.get("source_scope") or ""),
                package=str(raw_asset.get("package") or ""),
                replaces=AssetRef(**dict(raw_replaces)) if raw_replaces else None,
                _source_path=Path("<published-index>"),
                name=str(raw_asset.get("name") or ""),
                description=str(raw_asset.get("description") or ""),
                legacy_selection=dict(raw_asset.get("legacy_selection") or {}),
            )
            if (
                descriptor.renderer not in _SUPPORTED_RENDERERS
                or descriptor.source_scope not in _SOURCE_SCOPE_PRIORITY
                or not descriptor.domain
                or not descriptor.package
            ):
                raise AssetManifestError(
                    "Prompt 资产索引 descriptor 非法："
                    f"asset_ref={ref.model_dump()} renderer={descriptor.renderer!r} "
                    f"source_scope={descriptor.source_scope!r}"
                )
            descriptors[prompt_key] = descriptor
            contents[_ref_key(ref)] = content

        content_keys = {str(key) for key in raw_contents}
        descriptor_keys = set(descriptors)
        if content_keys != descriptor_keys:
            raise AssetManifestError(
                "Prompt 资产索引 contents 与 assets 不一致："
                f"missing={sorted(descriptor_keys - content_keys)} "
                f"extra={sorted(content_keys - descriptor_keys)}"
            )
        catalog = {
            "assets": [descriptors[key].index_record() for key in sorted(descriptors)],
            "providers": provider_records,
        }
        actual_revision = _canonical_json_digest(catalog)
        expected_revision = str(document.get("catalog_revision") or "")
        if actual_revision != expected_revision:
            raise AssetManifestError(
                "Prompt 资产索引 catalog_revision 不一致："
                f"expected={expected_revision} actual={actual_revision}"
            )
        return cls(
            descriptors=descriptors,
            contents=contents,
            provider_records=provider_records,
            revision=actual_revision,
        )

    def resolve(self, prompt_key: str) -> PromptAssetDescriptor:
        descriptor = self._descriptors.get(str(prompt_key))
        if descriptor is None:
            raise PromptAssetNotFoundError(
                f"Prompt asset 不存在于固定快照 {self.revision}：prompt_key={prompt_key}"
            )
        return descriptor

    @property
    def prompt_keys(self) -> tuple[str, ...]:
        return tuple(sorted(self._descriptors))

    def load_payload(self, prompt_key: str) -> dict[str, Any]:
        descriptor = self.resolve(prompt_key)
        cache_key = _ref_key(descriptor.ref)
        with self._cache_lock:
            cached = self._payload_cache.get(cache_key)
            if cached is not None:
                return cached
            content = self._contents[cache_key]
            payload = _build_payload(descriptor, content)
            self._payload_cache[cache_key] = payload
            return payload

    def render(self, prompt_key: str, variables: Mapping[str, Any]) -> dict[str, Any]:
        payload = self.load_payload(prompt_key)
        self.validate_variables(prompt_key, variables)
        return {
            **payload,
            "system_prompt": _render_template(
                payload["system_prompt_template"], variables
            ),
            "user_prompt": _render_template(payload["user_prompt_template"], variables),
        }

    def validate_variables(self, prompt_key: str, variables: Mapping[str, Any]) -> None:
        descriptor = self.resolve(prompt_key)
        missing = [
            name
            for name in descriptor.variables.required
            if _lookup_variable(variables, name) is _MISSING
        ]
        if missing:
            raise PromptAssetRenderError(
                f"Prompt 必填变量缺失：prompt_key={prompt_key} missing={missing} "
                f"asset_ref={descriptor.ref.model_dump()}"
            )

    def index_document(self, *, include_contents: bool = False) -> dict[str, Any]:
        document: dict[str, Any] = {
            "schema_version": "1",
            "catalog_revision": self.revision,
            "providers": [dict(record) for record in self._provider_records],
            "assets": [
                self._descriptors[key].index_record()
                for key in sorted(self._descriptors)
            ],
        }
        if include_contents:
            document["contents"] = {
                key: base64.b64encode(
                    self._contents[_ref_key(self._descriptors[key].ref)]
                ).decode("ascii")
                for key in sorted(self._descriptors)
            }
        return document


def _discover_manifest_paths(root: Path) -> list[Path]:
    if root.is_file():
        return [root]
    if not root.is_dir():
        raise AssetManifestError(f"Prompt package 根目录不存在：{root}")
    paths = {
        path.resolve()
        for filename in ("manifest.yaml", "manifest.yml", "manifest.json")
        for path in root.rglob(filename)
        if path.is_file()
    }
    if not paths:
        raise AssetManifestError(f"Prompt package 根目录没有 manifest：{root}")
    return sorted(paths, key=lambda item: str(item).replace("\\", "/"))


def _build_payload(descriptor: PromptAssetDescriptor, content: bytes) -> dict[str, Any]:
    try:
        body = _strip_frontmatter(content.decode("utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise AssetManifestError(
            f"Prompt asset 不是 UTF-8：asset_ref={descriptor.ref.model_dump()}"
        ) from exc
    if descriptor.renderer == "sectioned-markdown/v1":
        system_prompt, user_prompt = split_sectioned_prompt_body(body)
        system_prompt = _unwrap_outer_fence(system_prompt)
        user_prompt = _unwrap_outer_fence(user_prompt)
    elif descriptor.renderer == "plain-system/v1":
        system_prompt, user_prompt = body.strip(), ""
    else:
        raise AssetManifestError(
            f"不支持 Prompt renderer：{descriptor.renderer} asset_ref={descriptor.ref.model_dump()}"
        )
    return {
        "asset_ref": descriptor.ref.model_dump(),
        "domain": descriptor.domain,
        "prompt_key": descriptor.prompt_key,
        "renderer": descriptor.renderer,
        "system_prompt_template": system_prompt,
        "user_prompt_template": user_prompt,
        "variables": descriptor.variables.model_dump(),
    }


def _strip_frontmatter(text: str) -> str:
    normalized = text.lstrip("\ufeff")
    if not normalized.startswith("---"):
        return normalized
    parts = normalized.split("---", 2)
    return parts[2] if len(parts) == 3 else normalized


def _unwrap_outer_fence(section: str) -> str:
    if not section:
        return ""
    lines = section.strip().splitlines()
    first = next(
        (index for index, line in enumerate(lines) if line.strip().startswith("```")),
        None,
    )
    last = next(
        (
            index
            for index in range(len(lines) - 1, -1, -1)
            if lines[index].strip() == "```"
        ),
        None,
    )
    if first is None or last is None or last <= first:
        return section.strip()
    return "\n".join(lines[first + 1 : last]).strip()


_MISSING = object()


def _lookup_variable(values: Mapping[str, Any], path: str) -> Any:
    current: Any = values
    for part in path.split("."):
        if isinstance(current, Mapping) and part in current:
            current = current[part]
        else:
            return _MISSING
    return current


def _render_template(template: str, variables: Mapping[str, Any]) -> str:
    def replace(match: re.Match[str]) -> str:
        value = _lookup_variable(variables, match.group(1))
        if value is _MISSING or value is None:
            return ""
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False, default=str, indent=2)
        return str(value)

    return _TEMPLATE_VARIABLE.sub(replace, template).strip()


def _canonical_json_digest(value: Mapping[str, Any]) -> str:
    payload = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return f"sha256:{hashlib.sha256(payload.encode('utf-8')).hexdigest()}"


def _source_scope_priority(source_scope: str) -> int:
    return _SOURCE_SCOPE_PRIORITY.get(str(source_scope), -1)


def _ref_key(ref: AssetRef) -> tuple[str, str, str]:
    return ref.provider_id, ref.asset_key, ref.revision


@lru_cache(maxsize=4)
def _builtin_prompt_snapshot_from_root(root: str) -> PromptAssetSnapshot:
    root_path = Path(root).resolve()
    provider = BuiltinPromptProvider.from_root(root_path)
    return PromptAssetSnapshot.build([provider])


def builtin_prompt_snapshot(root: str | None = None) -> PromptAssetSnapshot:
    """Load an explicit source root or the currently published catalog."""

    if root:
        return _builtin_prompt_snapshot_from_root(str(Path(root).resolve()))
    # Local import avoids a module cycle: asset_index owns the default manager
    # and imports the snapshot/provider types from this module.
    from .asset_index import default_prompt_snapshot_manager

    return default_prompt_snapshot_manager().snapshot_for_run()


def load_builtin_prompt(
    prompt_key: str,
    *,
    root: str | Path | None = None,
    variables: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve one builtin Prompt by logical key, optionally rendering it."""

    snapshot = builtin_prompt_snapshot(str(Path(root).resolve()) if root else None)
    if variables is None:
        payload = snapshot.load_payload(prompt_key)
        return {
            **payload,
            "system_prompt": payload["system_prompt_template"],
            "user_prompt": payload["user_prompt_template"],
        }
    return snapshot.render(prompt_key, variables)
