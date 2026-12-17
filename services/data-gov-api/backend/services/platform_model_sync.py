"""Read platform model settings from the shared platform database and project them
into the governance llm_configs table. No cron or deployment script is required: the
backend starts this loop with its lifespan and retries until the platform DB is ready.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

DEFAULT_NAME = "平台默认模型（自动投影）"
LIGHT_NAME = "平台轻量模型（自动投影）"
EMBEDDING_NAME = "平台向量模型（自动投影）"
LOCK_KEY = 7834219001


def _logger():
    import logging

    return logging.getLogger(__name__)


def decrypt_sealed_model_key(sealed: str, runtime_token: str) -> str:
    """Decrypt platform ``enc:v1:<base64url>`` keys (AES-256-GCM, key=SHA256(token))."""
    value = str(sealed or "")
    token = str(runtime_token or "")
    if not value.startswith("enc:v1:") or not token:
        raise ValueError("sealed model key or runtime token missing")
    raw = base64.urlsafe_b64decode(value[len("enc:v1:"):] + "=" * (-len(value[len("enc:v1:"):]) % 4))
    if len(raw) < 12 + 16:
        raise ValueError("sealed model key is truncated")
    nonce, body = raw[:12], raw[12:]
    key = hashlib.sha256(token.encode("utf-8")).digest()
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    return AESGCM(key).decrypt(nonce, body, None).decode("utf-8")


def _platform_url() -> str:
    raw = str(os.environ.get("PLATFORM_DATABASE_URL") or "").strip()
    if raw.startswith("postgresql://"):
        return "postgresql+asyncpg://" + raw[len("postgresql://"):]
    if raw.startswith("postgres://"):
        return "postgresql+asyncpg://" + raw[len("postgres://"):]
    return raw


def _runtime_token() -> str:
    return str(os.environ.get("ONTOMATO_MODEL_RUNTIME_TOKEN") or "").strip()


def _settings_dict(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    return {}


def aggregate_platform_models(domains: list[dict], runtime_token: str) -> dict:
    """Merge all domains' models into the global governance configuration."""
    chat_default: Optional[dict] = None
    lightweight: Optional[dict] = None
    embedding: Optional[dict] = None
    extras: dict[str, dict] = {}
    context_window_tokens = 0
    for row in domains:
        settings = _settings_dict(row.get("settings"))
        models = settings.get("models") if isinstance(settings.get("models"), dict) else {}
        connections = settings.get("connections") if isinstance(settings.get("connections"), dict) else {}
        default_id = settings.get("defaultModel")
        lightweight_id = settings.get("lightweightModel")
        embedding_id = settings.get("embeddingModel")
        for model_id, model in models.items():
            if not isinstance(model, dict):
                continue
            declared = model.get("contextWindow")
            if isinstance(declared, (int, float)) and int(declared) > context_window_tokens:
                context_window_tokens = int(declared)
            connection = connections.get(model.get("connection")) if isinstance(connections, dict) else None
            if not isinstance(connection, dict) or not str(connection.get("apiBase") or "").strip():
                continue
            model_name = str(model.get("model") or model.get("name") or "").strip()
            if not model_name:
                continue
            try:
                api_key = decrypt_sealed_model_key(str(connection.get("apiKey") or ""), runtime_token)
            except Exception as exc:  # noqa: BLE001
                _logger().warning("platform model %s skipped: cannot decrypt apiKey (%s)", model_id, exc)
                continue
            entry = {
                "model_name": model_name,
                "base_url": str(connection.get("apiBase") or "").strip().rstrip("/"),
                "api_key": api_key,
            }
            if model_id == embedding_id or str(model.get("type") or "").lower() == "embedding":
                embedding = entry
            elif model_id == default_id:
                chat_default = entry
            elif model_id == lightweight_id:
                lightweight = entry
            else:
                extras[model_name] = entry
    if context_window_tokens <= 0:
        try:
            context_window_tokens = int(os.environ.get("PLATFORM_MODEL_CONTEXT_TOKENS", "128000"))
        except ValueError:
            context_window_tokens = 128000
    if chat_default is None:
        raise ValueError("平台没有可用的默认模型连接")
    return {
        "default": chat_default,
        "lightweight": lightweight or chat_default,
        "embedding": embedding,
        "extras": extras,
        "context_window_tokens": context_window_tokens,
    }


def _chat_config(tokens: int) -> dict:
    return {
        "context_window_tokens": tokens,
        "context_window_k": max(8, tokens // 1000),
        "max_input_tokens": int(tokens * 0.9375),
        "timeout_seconds": 120,
        "compatibility_profile": "auto",
        "reasoning_effort": "none",
    }


def _embedding_config() -> dict:
    return {"compatibility_profile": "auto", "reasoning_effort": "none"}


async def _upsert(svc, rows_by_name: dict, name: str, scene: str, entry: dict, config: dict, make_default: bool) -> None:
    existing = rows_by_name.get(name)
    if existing is not None:
        try:
            same_key = svc._decrypt_key(existing.api_key_encrypted) == entry["api_key"]
        except Exception:
            same_key = False
        same = (
            same_key
            and existing.scene == scene
            and existing.model_name == entry["model_name"]
            and str(existing.base_url or "").rstrip("/") == entry["base_url"]
            and (existing.config or {}) == config
            and (not make_default or bool(existing.is_active))
        )
        if same:
            return
        update = {
            "name": name,
            "scene": scene,
            "model_name": entry["model_name"],
            "base_url": entry["base_url"],
            "config": config,
        }
        if not same_key:
            update["api_key"] = entry["api_key"]
        if make_default:
            update["is_active"] = True
        await svc.update_config_model(existing.id, update)
        return
    await svc.create_config_model({
        "name": name,
        "scene": scene,
        "model_name": entry["model_name"],
        "base_url": entry["base_url"],
        "api_key": entry["api_key"],
        "is_active": True if make_default else False,
        "make_default": make_default,
        "config": config,
    })


async def sync_platform_models_once() -> dict:
    platform_url = _platform_url()
    token = _runtime_token()
    if not platform_url or not token:
        _logger().info("platform model sync skipped: PLATFORM_DATABASE_URL or ONTOMATO_MODEL_RUNTIME_TOKEN not configured")
        return {"status": "skipped"}
    from app.database import engine
    from services.llm_service import get_llm_service

    platform_engine = create_async_engine(platform_url, pool_pre_ping=True)
    try:
        platform_session = async_sessionmaker(platform_engine, class_=AsyncSession, expire_on_commit=False)
        async with platform_session() as platform_db:
            result = await platform_db.execute(
                text("select domain_id, settings::text as settings from agent_runtime.model_settings order by domain_id")
            )
            domains = [{"domain_id": row[0], "settings": row[1]} for row in result.all()]
        merged = aggregate_platform_models(domains, token)
        async with engine.connect() as lock_conn:
            got = (await lock_conn.execute(text("select pg_try_advisory_lock(:k)"), {"k": LOCK_KEY})).scalar()
            if not got:
                return {"status": "locked"}
            try:
                from app.database import AsyncSessionLocal

                async with AsyncSessionLocal() as db:
                    svc = get_llm_service(db)
                    rows = await svc.list_config_models()
                    by_name = {row.name: row for row in rows if row.name}
                    chat_cfg = _chat_config(merged["context_window_tokens"])
                    await _upsert(svc, by_name, DEFAULT_NAME, "default", merged["default"], chat_cfg, True)
                    await _upsert(svc, by_name, LIGHT_NAME, "lightweight", merged["lightweight"], chat_cfg, True)
                    if merged["embedding"]:
                        await _upsert(svc, by_name, EMBEDDING_NAME, "embedding", merged["embedding"], _embedding_config(), True)
                    for model_name, entry in merged["extras"].items():
                        await _upsert(svc, by_name, f"平台模型：{model_name}", "default", entry, chat_cfg, False)
                try:
                    from services.ai_runtime.llm_factory import clear_langchain_llm_cache

                    clear_langchain_llm_cache()
                except Exception:
                    pass
                return {"status": "synced", "default": merged["default"]["model_name"],
                        "embedding": (merged["embedding"] or {}).get("model_name")}
            finally:
                await lock_conn.execute(text("select pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
                await lock_conn.commit()
    finally:
        await platform_engine.dispose()


async def run_platform_model_sync_loop(stop_event: asyncio.Event) -> None:
    interval = 60
    try:
        interval = max(10, int(os.environ.get("PLATFORM_MODEL_SYNC_INTERVAL_SECONDS", "60")))
    except ValueError:
        pass
    while not stop_event.is_set():
        try:
            result = await sync_platform_models_once()
            if result.get("status") == "synced":
                _logger().info("platform model sync: %s", result)
        except Exception as exc:  # noqa: BLE001
            _logger().warning("platform model sync failed (will retry): %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue
