"""Exercise explicit canvas snapshot creation against the opt-in PostgreSQL fixture."""

import pytest

from test_logical_composition_sync_postgres import _seed_source, postgres_url  # noqa: F401


@pytest.mark.integration
@pytest.mark.asyncio
async def test_canvas_snapshot_rejects_stale_review_and_duplicate_name(postgres_url, tmp_path):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.api.data_access.canvas_composition_datasets import router
    from app.database import _DEFAULT_PERMISSIONS, get_db
    from app.database_schema import prepare_database_schema
    from app.deps import get_current_identity
    from app.models import DataSource, DatasourceRow, Project, TableSchema, User
    from app.models.roles import Permission

    prepare_database_schema(postgres_url)
    engine = create_async_engine(postgres_url.replace("postgresql://", "postgresql+asyncpg://", 1))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as db:
            project = Project(name="Snapshot acceptance", work_dir=str(tmp_path))
            actor = User(username="snapshot_fixture", password_hash="unused-fixture", is_superuser=True)
            permission = next(item for item in _DEFAULT_PERMISSIONS if item["code"] == "datasource.manage")
            db.add_all([project, actor, Permission(**permission)])
            await db.flush()
            project_id = project.id
            left = await _seed_source(db, project_id, "orders", [{"id": 100}, {"id": 200}])
            right = await _seed_source(db, project_id, "order_detail", [
                {"order_id": 100, "label": "Matched detail"}, {"order_id": 300, "label": "Orphan detail"},
            ])
            await db.commit()

        async def get_test_db():
            async with sessions() as db:
                yield db

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = get_test_db
        app.dependency_overrides[get_current_identity] = lambda: actor
        url = "/canvas-composition-datasets"
        params = {"project_id": project_id}
        payload = {
            "kind": "join", "name": "reviewed_orders", "key_fields": ["order_number"],
            "sources": [{"datasource_id": source, "table_name": table} for source, table, _ in (left, right)],
            "joins": [{"type": "left", "left_source": 0, "left_field": "id", "right_field": "order_id"}],
            "columns": [{"name": "order_number", "source": 0, "field": "id"},
                        {"name": "label", "source": 1, "field": "label"}],
        }
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
            preview = await client.post(f"{url}/preview", params=params, json=payload)
            assert preview.status_code == 200, preview.text
            old_fingerprint = preview.json()["data"]["result_fingerprint"]

            # Changing an existing source row invalidates a real review receipt.
            async with sessions.begin() as db:
                row = (await db.scalars(select(DatasourceRow).where(
                    DatasourceRow.datasource_id == right[0], DatasourceRow.row_index == 0,
                ))).one()
                row.row_data = {**row.row_data, "label": "Revised detail"}
            stale = await client.post(url, params={**params, "expected_result": old_fingerprint}, json=payload)
            assert stale.status_code == 400 and "重新预览" in stale.json()["detail"], stale.text
            async with sessions() as db:
                assert set((await db.scalars(select(DataSource.id))).all()) == {left[0], right[0]}
                assert await db.scalar(select(func.count()).select_from(TableSchema)) == 2
                assert await db.scalar(select(func.count()).select_from(DatasourceRow)) == 4

            preview = await client.post(f"{url}/preview", params=params, json=payload)
            assert preview.status_code == 200, preview.text
            reviewed = preview.json()["data"]
            reviewed_params = {**params, "expected_result": reviewed["result_fingerprint"]}
            assert reviewed_params["expected_result"] != old_fingerprint
            expected = [{"order_number": 100, "label": "Revised detail"}, {"order_number": 200, "label": None}]
            assert reviewed["sample"] == expected
            created = await client.post(url, params=reviewed_params, json=payload)
            assert created.status_code == 200, created.text
            snapshot = created.json()["data"]
            assert snapshot["row_count"] == 2
            assert snapshot["datasource_id"] not in {left[0], right[0]}
            assert snapshot["table_name"].startswith("cv_")

            duplicate = await client.post(url, params=reviewed_params, json=payload)
            assert duplicate.status_code == 400 and "同名画布数据集" in duplicate.json()["detail"], duplicate.text

        async with sessions() as db:
            table = (await db.scalars(select(TableSchema).where(
                TableSchema.data_source_id == snapshot["datasource_id"],
            ))).one()
            assert (table.table_name, table.row_count) == (snapshot["table_name"], 2)
            rows = (await db.scalars(select(DatasourceRow).where(
                DatasourceRow.datasource_id == snapshot["datasource_id"], DatasourceRow.table_name == table.table_name,
            ).order_by(DatasourceRow.row_index))).all()
            assert [row.row_data for row in rows] == expected
            assert {row.data_revision_id for row in rows} == {snapshot["data_revision_id"]}
    finally:
        await engine.dispose()
