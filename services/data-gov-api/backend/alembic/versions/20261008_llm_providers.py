"""模型连接与凭据拆表（llm_providers）+ 模型档案引用连接。

背景（2026-10-08 用户拍板"按建议来"）：模型档案原本一行同时装连接与模型，
导致同一端点上再加一条候选模型也要**重新填一次 API Key**。本迁移：

1. 建 `llm_providers`（name / base_url / api_key_encrypted / is_active）；
2. `llm_configs` 加 `provider_id`（外键 `SET NULL`，并保留原 `base_url`/`api_key_encrypted`
   作为兼容快照）；
3. 存量按 **(base_url, api_key_encrypted)** 归并成连接并回填 `provider_id`
   —— 三个受管场景通常共用同一个端点与密钥，会收敛成一条连接。

回退安全：downgrade 只删列/删表，模型档案自己的 `base_url`/`api_key_encrypted`
一直在，删掉 provider 引用后行为回到拆分前。
"""

from alembic import op
import sqlalchemy as sa


revision = "20261008_llm_providers"
down_revision = "20261008_llm_config_candidates"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())

    if "llm_providers" not in tables:
        op.create_table(
            "llm_providers",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("name", sa.String(length=150), nullable=False),
            sa.Column("base_url", sa.String(length=500), nullable=False),
            sa.Column("api_key_encrypted", sa.Text(), nullable=True),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
        )
        op.create_index("idx_llm_provider_active", "llm_providers", ["is_active"])

    columns = {column["name"] for column in sa.inspect(bind).get_columns("llm_configs")}
    if "provider_id" not in columns:
        op.add_column("llm_configs", sa.Column("provider_id", sa.Integer(), nullable=True))
        op.create_foreign_key(
            "fk_llm_configs_provider",
            "llm_configs",
            "llm_providers",
            ["provider_id"],
            ["id"],
            ondelete="SET NULL",
        )
        op.create_index("ix_llm_configs_provider_id", "llm_configs", ["provider_id"])

    # 存量归并：按 (base_url, **解密后的密钥**) 分组，每组一条连接；名字用端点主机名。
    # 注意：Fernet 加密带随机 IV，**同一密钥每次加密的密文都不同**，所以不能按密文分组
    # （第一版就是这么写的，结果同一端点裂成 3 条连接，见 20261008_llm_provider_merge）。
    from services.llm_service import LLMService

    service = LLMService()

    def decrypted(value):
        return service._decrypt_key(value) if value else None

    existing: dict[tuple[str, str], int] = {}
    for row in bind.execute(
        sa.text("SELECT id, base_url, api_key_encrypted FROM llm_providers")
    ).fetchall():
        existing[(row.base_url or "", decrypted(row.api_key_encrypted) or "")] = row.id

    groups: dict[tuple[str, str], list[int]] = {}
    for row in bind.execute(
        sa.text(
            "SELECT id, base_url, api_key_encrypted FROM llm_configs "
            "WHERE base_url IS NOT NULL AND base_url <> '' ORDER BY id"
        )
    ).fetchall():
        key = decrypted(row.api_key_encrypted) or ""
        groups.setdefault((row.base_url, key), []).append(row.id)

    for (base_url, key), config_ids in groups.items():
        provider_id = existing.get((base_url, key))
        if provider_id is None:
            host = base_url.split("://", 1)[-1].split("/", 1)[0] or "模型连接"
            provider_id = bind.execute(
                sa.text(
                    """
                    INSERT INTO llm_providers (name, base_url, api_key_encrypted, is_active, created_at, updated_at)
                    VALUES (:name, :base_url, :api_key, true, now(), now())
                    RETURNING id
                    """
                ),
                {
                    "name": f"{host} 连接",
                    "base_url": base_url,
                    "api_key": next(
                        (
                            row.api_key_encrypted
                            for row in bind.execute(
                                sa.text(
                                    "SELECT api_key_encrypted FROM llm_configs WHERE id = :id"
                                ),
                                {"id": config_ids[0]},
                            ).fetchall()
                        ),
                        None,
                    ),
                },
            ).scalar_one()
            existing[(base_url, key)] = provider_id
        bind.execute(
            sa.text("UPDATE llm_configs SET provider_id = :pid WHERE id = ANY(:ids)"),
            {"pid": provider_id, "ids": config_ids},
        )


def downgrade() -> None:
    bind = op.get_bind()
    indexes = {index["name"] for index in sa.inspect(bind).get_indexes("llm_configs")}
    if "ix_llm_configs_provider_id" in indexes:
        op.drop_index("ix_llm_configs_provider_id", table_name="llm_configs")
    op.execute("ALTER TABLE llm_configs DROP CONSTRAINT IF EXISTS fk_llm_configs_provider")
    columns = {column["name"] for column in sa.inspect(bind).get_columns("llm_configs")}
    if "provider_id" in columns:
        op.drop_column("llm_configs", "provider_id")
    op.execute("DROP TABLE IF EXISTS llm_providers")
