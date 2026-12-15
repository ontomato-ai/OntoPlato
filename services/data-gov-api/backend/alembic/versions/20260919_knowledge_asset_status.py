"""知识资产状态：把"候选"从一个称呼变成一个有值的状态。

背景（2026-09-19 用户拍板"先做 1 和 2"）：知识层一直用"候选对象/候选关系/…"来称呼，
但五张资产表**根本没有状态字段**——所谓"候选"只是界面和 Skill 里的措辞。于是它看起来像
草稿区，实际是企业的**语义资产库**；用户也分不清"这条到底有没有被本体采纳"。

本迁移给五类知识资产加上显式状态：

- `candidate`（默认）：尚未被本体采纳的语义资产；
- `deprecated`：人/Agent 明确判定不再使用（保留依据，不删除）；
- `adopted`：**由平台维护**——某条资产被本体元素引用（`ontology_knowledge_references`）
  即为已采纳；该值由引用对账写入/回退，不作为人工可设状态（接口会拒绝手填 `adopted`，
  避免"状态"与"引用事实"两份真相）。

"落点"（被哪个本体对象/属性/关系/域引用）不冗余存储：它由 `ontology_knowledge_references`
实时聚合得出，状态与落点分开：**状态是决定，落点是事实**。
"""

from alembic import op
import sqlalchemy as sa


revision = "20260919_knowledge_asset_status"
down_revision = "20260919_knowledge_mining_ledger"
branch_labels = None
depends_on = None


_ASSET_TABLES = (
    "knowledge_objects",
    "knowledge_terms",
    "knowledge_rules",
    "knowledge_relations",
    "knowledge_flows",
)


def upgrade() -> None:
    for table_name in _ASSET_TABLES:
        op.add_column(
            table_name,
            sa.Column(
                "status",
                sa.String(length=32),
                nullable=False,
                server_default="candidate",
            ),
        )


def downgrade() -> None:
    for table_name in _ASSET_TABLES:
        op.drop_column(table_name, "status")
