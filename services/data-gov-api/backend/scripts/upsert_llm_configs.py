"""批量写入或更新 LLM 配置。

用法示例：
python3 scripts/upsert_llm_configs.py \
  --name "生产环境通用大模型" \
  --base-url "https://llm-gateway.example/v1" \
  --model-name "configured-chat-model" \
  --api-key "sk-xxxx" \
  --scenes default
"""

import argparse
import asyncio
import base64
import hashlib
import os
from typing import List
from urllib.parse import urlparse

import asyncpg
from cryptography.fernet import Fernet


def parse_args() -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(description="批量写入或更新 LLM 配置")
    parser.add_argument("--name", required=True, help="配置名称")
    parser.add_argument("--base-url", required=True, help="LLM 兼容接口地址")
    parser.add_argument("--model-name", required=True, help="模型名称")
    parser.add_argument("--api-key", required=True, help="API Key")
    parser.add_argument(
        "--priority",
        type=int,
        default=0,
        help="优先级，数字越小越优先",
    )
    parser.add_argument(
        "--timeout-seconds",
        type=int,
        default=None,
        help="场景请求超时秒数，会写入 llm_configs.config.timeout_seconds",
    )
    parser.add_argument(
        "--scenes",
        nargs="+",
        default=["default"],
        help="要写入的场景列表",
    )
    return parser.parse_args()


def normalize_scene(scene: str) -> str:
    """Only the three system-managed LLM config scenes are persisted."""
    normalized = (scene or "").strip().lower()
    if normalized in {"lightweight", "embedding"}:
        return normalized
    return "default"


async def upsert_configs(
    *,
    name: str,
    base_url: str,
    model_name: str,
    api_key: str,
    priority: int,
    scenes: List[str],
    timeout_seconds: int | None,
) -> None:
    """按场景批量 upsert 全局 LLM 配置。"""
    db_url = os.getenv("DATABASE_URL", "postgresql+asyncpg://datagov:datagov@localhost:5432/datagov")
    conn = await asyncpg.connect(_build_asyncpg_dsn(db_url))
    encrypted_key = _encrypt_api_key(api_key)
    results = []

    try:
        async with conn.transaction():
            for scene in sorted({normalize_scene(scene) for scene in scenes}):
                # 先将同场景现有激活配置置为非激活，确保新配置能立即生效。
                await conn.execute(
                    """
                    UPDATE llm_configs
                    SET is_active = FALSE, updated_at = NOW()
                    WHERE project_id IS NULL
                      AND scene = $1
                      AND is_active = TRUE
                    """,
                    scene,
                )

                existing = await conn.fetchrow(
                    """
                    SELECT id
                    FROM llm_configs
                    WHERE project_id IS NULL
                      AND scene = $1
                      AND name = $2
                    LIMIT 1
                    """,
                    scene,
                    name,
                )

                config_json = {
                    "provider": "openai_compat",
                    "model_id": model_name,
                    "debug_enabled": True,
                }
                if timeout_seconds is not None and timeout_seconds > 0:
                    config_json["timeout_seconds"] = timeout_seconds

                if existing is None:
                    inserted = await conn.fetchrow(
                        """
                        INSERT INTO llm_configs (
                            project_id,
                            name,
                            scene,
                            model_name,
                            base_url,
                            api_key_encrypted,
                            is_active,
                            priority,
                            config,
                            created_at,
                            updated_at
                        )
                        VALUES (NULL, $1, $2, $3, $4, $5, TRUE, $6, $7::jsonb, NOW(), NOW())
                        RETURNING id
                        """,
                        name,
                        scene,
                        model_name,
                        base_url,
                        encrypted_key,
                        priority,
                        _to_json_text(config_json),
                    )
                    results.append((scene, "created", inserted["id"]))
                else:
                    await conn.execute(
                        """
                        UPDATE llm_configs
                        SET name = $2,
                            model_name = $3,
                            base_url = $4,
                            api_key_encrypted = $5,
                            is_active = TRUE,
                            priority = $6,
                            config = $7::jsonb,
                            updated_at = NOW()
                        WHERE id = $1
                        """,
                        existing["id"],
                        name,
                        model_name,
                        base_url,
                        encrypted_key,
                        priority,
                        _to_json_text(config_json),
                    )
                    results.append((scene, "updated", existing["id"]))
    finally:
        await conn.close()

    print("LLM 配置写入完成：")
    for scene, action, config_id in results:
        print(f"- scene={scene} action={action} id={config_id}")


def main() -> None:
    """脚本入口。"""
    args = parse_args()
    asyncio.run(
        upsert_configs(
            name=args.name,
            base_url=args.base_url,
            model_name=args.model_name,
            api_key=args.api_key,
            priority=args.priority,
            scenes=args.scenes,
            timeout_seconds=args.timeout_seconds,
        )
    )


def _build_asyncpg_dsn(database_url: str) -> str:
    """将 SQLAlchemy 风格的 DATABASE_URL 转为 asyncpg 可识别的 DSN。"""
    return database_url.replace("postgresql+asyncpg://", "postgresql://", 1)


def _encrypt_api_key(api_key: str) -> str:
    """按项目当前口径加密 API Key。"""
    encryption_key = os.getenv("ENCRYPTION_KEY") or "default-llm-key"
    key_hash = hashlib.sha256(encryption_key.encode()).digest()
    cipher = Fernet(base64.urlsafe_b64encode(key_hash))
    return cipher.encrypt(api_key.encode()).decode()


def _to_json_text(value: dict) -> str:
    """避免额外依赖，使用最小 JSON 序列化。"""
    import json

    return json.dumps(value, ensure_ascii=False)


if __name__ == "__main__":
    main()
