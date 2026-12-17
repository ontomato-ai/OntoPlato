"""模型连接凭据指纹（`llm_providers.credential_fingerprint`）+ 唯一索引。

背景：`20261008_llm_providers` / `20261008_llm_provider_merge` 已经按
"同一端点 + 同一（解密后）密钥"归并过存量连接，但**只有迁移那一刻**去重——
之后配置页再新建一条同端点同密钥的连接，还是会安静地长出来（用户看到两条一模一样的
连接，运行时各挂各的档案，改一处生效不了另一处）。

本迁移把"连接唯一"变成数据库不变量：

1. 加列 `credential_fingerprint`（String(64)），内容是
   `sha256(base_url + "\\n" + 解密后的 api_key)` 的十六进制摘要——**只存摘要，不存明文密钥**；
2. 先按 (base_url, **解密后的密钥**) 再归并一次已有重复行（保留 id 最小、引用重指、删多余），
   否则回填指纹后建唯一索引会直接撞车；
3. 回填指纹；
4. 建唯一索引 `uq_llm_providers_credential`。

为什么不能拿 `api_key_encrypted` 判等：Fernet 加密带随机 IV，**同一密钥每次加密的密文
都不同**，按密文分组必然把同一个端点拆开（2026-10-08 真机把同一端点裂成 3 条，见
`20261008_llm_provider_merge`）。指纹的输入是**解密后的明文密钥**，因此与"比解密值"等价，
但落库的是单向摘要。

幂等：列/索引已存在就跳过；重复归并是 no-op（同签名只剩一条）。
downgrade：删索引 + 删列；被删掉的重复连接不回滚（它们只是同端点同密钥的副本）。
"""

from alembic import op
import sqlalchemy as sa


revision = "20261008_llm_provider_credential_fingerprint"
down_revision = "20261008_llm_config_active_not_null"
branch_labels = None
depends_on = None


FINGERPRINT_INDEX = "uq_llm_providers_credential"


def upgrade() -> None:
    bind = op.get_bind()
    if "llm_providers" not in set(sa.inspect(bind).get_table_names()):
        return

    # 复用服务层的实现（含 base_url 归一化），保证"迁移回填的指纹"与"服务层写入的指纹"
    # 对同一份数据算出同一个值——否则唯一索引会被误判成冲突。
    from services.llm_service import LLMService, build_llm_credential_fingerprint

    service = LLMService()

    def decrypted(value):
        return service._decrypt_key(value) if value else None

    columns = {column["name"] for column in sa.inspect(bind).get_columns("llm_providers")}
    if "credential_fingerprint" not in columns:
        op.add_column(
            "llm_providers",
            sa.Column("credential_fingerprint", sa.String(length=64), nullable=True),
        )

    # 1) 归并重复连接：保留 id 最小的一条，把引用重指过去，再删多余的（与 merge 迁移同款）。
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
        bind.execute(
            sa.text("UPDATE llm_configs SET provider_id = :keep WHERE provider_id = :duplicate"),
            {"keep": kept_id, "duplicate": row.id},
        )
        bind.execute(sa.text("DELETE FROM llm_providers WHERE id = :id"), {"id": row.id})

    # 2) 回填指纹（只写 sha256 摘要；密钥解不开时按"空密钥"参与，与归并时的口径一致）。
    for row in bind.execute(
        sa.text("SELECT id, base_url, api_key_encrypted FROM llm_providers")
    ).fetchall():
        fingerprint = build_llm_credential_fingerprint(
            row.base_url, decrypted(row.api_key_encrypted)
        )
        bind.execute(
            sa.text("UPDATE llm_providers SET credential_fingerprint = :fp WHERE id = :id"),
            {"fp": fingerprint, "id": row.id},
        )

    # 3) 唯一索引（幂等：已存在就跳过）
    indexes = {index["name"] for index in sa.inspect(bind).get_indexes("llm_providers")}
    if FINGERPRINT_INDEX not in indexes:
        op.create_index(
            FINGERPRINT_INDEX,
            "llm_providers",
            ["credential_fingerprint"],
            unique=True,
        )


def downgrade() -> None:
    bind = op.get_bind()
    if "llm_providers" not in set(sa.inspect(bind).get_table_names()):
        return
    indexes = {index["name"] for index in sa.inspect(bind).get_indexes("llm_providers")}
    if FINGERPRINT_INDEX in indexes:
        op.drop_index(FINGERPRINT_INDEX, table_name="llm_providers")
    columns = {column["name"] for column in sa.inspect(bind).get_columns("llm_providers")}
    if "credential_fingerprint" in columns:
        op.drop_column("llm_providers", "credential_fingerprint")
