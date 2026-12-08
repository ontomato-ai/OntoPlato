"""Resolve explicit model providers while preserving legacy endpoint configs."""

from urllib.parse import urlsplit


_OFFICIAL_ENDPOINT_PROVIDERS = {
    "api.deepseek.com": "deepseek",
    "api.openai.com": "openai",
}

_GENERIC_PROVIDER_ALIASES = {
    "",
    "configured",
    "custom",
    "openai_compat",
    "openai-compatible",
    "openai_compatible",
    "private",
}

_COMPATIBILITY_PROFILES = {
    "openai_compat": ("openai_compat", "standard"),
    "chat_template_kwargs": ("openai_compat", "chat_template_kwargs"),
    "deepseek": ("deepseek", "standard"),
    "openai": ("openai", "standard"),
}


def resolve_configured_provider(
    explicit_provider: str | None,
    base_url: str | None,
) -> str:
    explicit = str(explicit_provider or "").strip().lower()
    if explicit and explicit not in _GENERIC_PROVIDER_ALIASES:
        return explicit
    hostname = (urlsplit(str(base_url or "").strip()).hostname or "").lower()
    return _OFFICIAL_ENDPOINT_PROVIDERS.get(hostname, "openai_compat")


def resolve_compatibility_profile(
    compatibility_profile: str | None,
    explicit_provider: str | None,
    base_url: str | None,
) -> tuple[str, str]:
    profile = str(compatibility_profile or "").strip().lower()
    if profile == "auto":
        return resolve_configured_provider(explicit_provider, base_url), "standard"
    if profile in _COMPATIBILITY_PROFILES:
        return _COMPATIBILITY_PROFILES[profile]
    return resolve_configured_provider(explicit_provider, base_url), "standard"
