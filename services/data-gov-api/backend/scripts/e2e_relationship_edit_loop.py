"""E2E: relationship fact closed loop (create → edit reason → re-point → delete)."""
import asyncio

from app.database import AsyncSessionLocal
from services.relationship_recognition import confirm_project_relationships
from services.source_relationship_facts import (
    delete_project_source_relationship_fact,
    list_project_source_relationship_facts,
    update_project_source_relationship_fact,
)

SOURCE = {"datasource_id": 33, "table_name": "af_reason", "field_name": "id"}
TARGET = {"datasource_id": 33, "table_name": "af_audit_record", "field_name": "id"}
NEW_TARGET = {"datasource_id": 33, "table_name": "af_evidence", "field_name": "id"}


def find(facts, source, target):
    return next(
        (
            item for item in facts
            if item["source"]["table_name"] == source["table_name"]
            and item["source"]["field_name"] == source["field_name"]
            and item["target"]["table_name"] == target["table_name"]
            and item["target"]["field_name"] == target["field_name"]
        ),
        None,
    )


async def main() -> None:
    async with AsyncSessionLocal() as db:
        # 自清理：先清掉同一端点可能残留的事实与复核记录（幂等重跑）
        from sqlalchemy import delete as sa_delete

        from app.models import RelationshipCandidateReview, SourceRelationshipFact

        await db.execute(
            sa_delete(SourceRelationshipFact).where(
                SourceRelationshipFact.project_id == 23,
                SourceRelationshipFact.source_table_name == SOURCE["table_name"],
                SourceRelationshipFact.source_field_name == SOURCE["field_name"],
                SourceRelationshipFact.target_table_name == TARGET["table_name"],
                SourceRelationshipFact.target_field_name == TARGET["field_name"],
            )
        )
        await db.execute(
            sa_delete(RelationshipCandidateReview).where(
                RelationshipCandidateReview.project_id == 23,
                RelationshipCandidateReview.source_table_name == SOURCE["table_name"],
                RelationshipCandidateReview.source_field_name == SOURCE["field_name"],
                RelationshipCandidateReview.target_table_name == TARGET["table_name"],
                RelationshipCandidateReview.target_field_name == TARGET["field_name"],
            )
        )
        await db.commit()

        # 1) 创建（与人工连线同一写入链路的确认接口）
        created = await confirm_project_relationships(
            db,
            project_id=23,
            candidates=[{**{"source": SOURCE, "target": TARGET}, "reason": "E2E 循环测试", "composite": False}],
            user_id=1,
        )
        await db.commit()
        print("1 create confirmed_count:", created.get("confirmed_count"))
        assert created.get("confirmed_count") == 1

        # 2) 编辑说明
        updated = await update_project_source_relationship_fact(
            db,
            project_id=23,
            source=SOURCE,
            target=TARGET,
            semantic_reason="E2E 修改后的关系说明",
        )
        print("2 edit reason success:", updated.get("success"), "| endpoints_changed:", updated.get("endpoints_changed"))
        assert updated.get("success") and not updated.get("endpoints_changed")
        facts = await list_project_source_relationship_facts(db, project_id=23, datasource_id=33)
        item = find(facts, SOURCE, TARGET)
        print("2 persisted reason:", item["semantic_reason"])
        assert item["semantic_reason"] == "E2E 修改后的关系说明"

        # 3) 重新指向端点（来源不变，目标改为 af_evidence.id）
        repointed = await update_project_source_relationship_fact(
            db,
            project_id=23,
            source=SOURCE,
            target=TARGET,
            new_target=NEW_TARGET,
            semantic_reason="E2E 换端点后的说明",
        )
        print("3 repoint success:", repointed.get("success"), "| endpoints_changed:", repointed.get("endpoints_changed"))
        assert repointed.get("success") and repointed.get("endpoints_changed")
        facts = await list_project_source_relationship_facts(db, project_id=23, datasource_id=33)
        print("3 old gone:", find(facts, SOURCE, TARGET) is None, "| new present:", find(facts, SOURCE, NEW_TARGET) is not None)
        assert find(facts, SOURCE, TARGET) is None
        assert find(facts, SOURCE, NEW_TARGET) is not None

        # 4) 删除新端点事实
        removed = await delete_project_source_relationship_fact(
            db,
            project_id=23,
            source=SOURCE,
            target=NEW_TARGET,
        )
        print("4 delete success:", removed.get("success"))
        assert removed.get("success")
        facts = await list_project_source_relationship_facts(db, project_id=23, datasource_id=33)
        print("4 gone:", find(facts, SOURCE, NEW_TARGET) is None)
        assert find(facts, SOURCE, NEW_TARGET) is None

    print("LOOP OK")


asyncio.run(main())
