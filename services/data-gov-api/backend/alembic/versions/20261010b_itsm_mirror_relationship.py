"""删除内置行业模板 `ind_itsm` 的双向重复关系（镜像边）。

背景（2026-10-10）：从「ITSM工单分析」模板建项目会 500，后端返回
``BidirectionalRelationshipConflictError: 检测到 1 组双向重复关系；同一对象对只能保留一个主业务方向。``

根因：该模板的 `itsm_order` 与 `department` 之间存在镜像边——
- `itsm_order -> department`「归属科室 / 归员工段」（两条外键合并成一行）
- `department -> itsm_order`「处理工单」

`model_relationships` 的唯一键是 ``(industry_id, from_class_name, to_class_name)``，
方向相反的镜像边不被唯一键拦下，但项目模板初始化走本体写入门禁
（`services/ontology_relationship_contract.find_bidirectional_relationship_conflicts`）时被拒。

修法（不丢字段覆盖）：把反向那条**翻正**为 `itsm_order -> department`「归属处理组」，
它的外键说明折进同一方向的既有关系里；模型库种子（`IndustryTemplate/02-hangye/seed_industry_templates.sql`）
已同步修正。但：

1. 种子只做 UPSERT（文件头写明 "no destructive deletes"），**旧行不会被它删掉**；
2. 种子只在 `scripts/bootstrap_deployment.py` → `initialize_seed_data()` 路径执行
   （离线镜像 `Dockerfile.offline` 把 `IndustryTemplate/` 拷到 `/IndustryTemplate`，能找到种子文件；
   本地开发镜像 `Dockerfile` 只 `COPY backend`，**找不到种子文件**，`_seed_model_library` 直接抛错）。

所以本迁移必须**自足**：既删除存量库里的反向行，也把折叠后的关系名与描述写回，
不依赖种子是否被执行。幂等：重复执行无副作用。仅作用于内置模板 `ind_itsm`，
不动客户自己维护的模型库数据，也不动任何项目级本体。

Revision ID: 20261010b_itsm_mirror_relationship
Revises: 20261010_remove_passthrough_mode
"""

from alembic import op
import sqlalchemy as sa


revision = "20261010b_itsm_mirror_relationship"
down_revision = "20261010_remove_passthrough_mode"
branch_labels = None
depends_on = None

_ITSM_MIRROR = {
    "industry_id": "ind_itsm",
    "from_class_name": "department",
    "to_class_name": "itsm_order",
}

# 与 `IndustryTemplate/02-hangye/seed_industry_templates.sql` 里重新生成后的那一行保持一致。
_ITSM_KEPT = {
    "industry_id": "ind_itsm",
    "from_class_name": "itsm_order",
    "to_class_name": "department",
    "relation_type": "归属科室/归员工段/归属处理组",
    "description": (
        "归属：itsm_order.Department Unit ID = Department.Department ID，表示ITSM工单归属某个科室组织单元。；"
        "归属：itsm_order.Work Section Unit ID = Department.Department ID，表示ITSM工单归属某个工段组组织单元。；"
        "归属：itsm_order.Processing Group Unit ID = Department.Department ID，表示ITSM工单归属某个处理组组织单元。"
    ),
}


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("model_relationships"):
        return
    bind.execute(
        sa.text(
            "DELETE FROM model_relationships "
            "WHERE industry_id = :industry_id "
            "  AND from_class_name = :from_class_name "
            "  AND to_class_name = :to_class_name"
        ),
        _ITSM_MIRROR,
    )
    bind.execute(
        sa.text(
            "UPDATE model_relationships "
            "SET relation_type = :relation_type, description = :description "
            "WHERE industry_id = :industry_id "
            "  AND from_class_name = :from_class_name "
            "  AND to_class_name = :to_class_name"
        ),
        _ITSM_KEPT,
    )


def downgrade() -> None:
    """不恢复：这条关系是被判定为非法的镜像边，恢复它会让该模板重新建不出项目。"""
    return
