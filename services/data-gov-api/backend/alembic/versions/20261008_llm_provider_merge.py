"""合并"同一端点 + 同一密钥"的重复模型连接。

背景：`20261008_llm_providers` 的第一版按 `api_key_encrypted` **密文**分组，而 Fernet
加密带随机 IV——**同一密钥每次加密密文都不同**，于是同一个端点在真机上裂成了 3 条连接
（default/lightweight/embedding 各一条，密钥其实是同一个）。

本迁移按 (base_url, **解密后的密钥**) 重新归并：保留 id 最小的那条，把引用重指过去，
删掉多余的连接。对新库是 no-op（第一版迁移已按解密后密钥分组）。
"""

from alembic import op
import sqlalchemy as sa


revision = "20261008_llm_provider_merge"
down_revision = "20261008_llm_providers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    from services.llm_service import LLMService

    service = LLMService()

    def decrypted(value):
        return service._decrypt_key(value) if value else None

    rows = bind.execute(
        sa.text("SELECT id, base_url, api_key_encrypted FROM llm_providers ORDER BY id")
    ).fetchall()
    keep: dict[tuple[str, str], int] = {}
    for row in rows:
        signature = (row.base_url or "", decrypted(row.api_key_encrypted) or "")
        kept_id = keep.get(signature)
        if kept_id is None:
            keep[signature] = row.id
            continue
        # 重复连接：引用重指到保留的那条，然后删除自己
        bind.execute(
            sa.text("UPDATE llm_configs SET provider_id = :keep WHERE provider_id = :duplicate"),
            {"keep": kept_id, "duplicate": row.id},
        )
        bind.execute(sa.text("DELETE FROM llm_providers WHERE id = :id"), {"id": row.id})


def downgrade() -> None:
    # 合并不可逆（被删的连接只是同一端点同一密钥的副本），无需回滚动作。
    pass
