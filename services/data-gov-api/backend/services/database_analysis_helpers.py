"""数据库源分析辅助函数

这些函数用于持久化数据库源分析结果。
"""
from typing import Dict, Any, List, Optional
from datetime import datetime
import uuid
import json
from sqlalchemy.ext.asyncio import AsyncSession
from app.models import Project, DataSource, User, ArtifactBundle, ArtifactItem, LogicalTableCandidate, ConfirmedLogicalTable


async def _persist_database_analysis_bundle(
    db: AsyncSession,
    project: Project,
    datasource: DataSource,
    current_user: User,
    analysis_result: Dict[str, Any],
) -> ArtifactBundle:
    """持久化数据库源分析结果

    与文件源分析不同，数据库源分析：
    1. 不需要 LLM 配置（Schema 是确定的）
    2. 可能有多个表
    3. 包含关系信息
    """
    from app.api.data_access import (
        _generate_source_analysis_run_id,
        _generate_artifact_bundle_id,
        _build_artifact_producer,
        _upload_artifact_payload,
        _normalize_manifest_status,
        _normalize_manifest_next_action,
        _build_artifact_common_fields,
    )
    from app.models import ArtifactBundle, ArtifactItem, LogicalTableCandidate, ConfirmedLogicalTable
    from datetime import datetime
    import uuid

    analysis_run_id = _generate_source_analysis_run_id()
    created_at = datetime.now().isoformat()

    # 构建候选表定义（数据库版本）
    candidate_defs = _build_database_candidate_defs(datasource, analysis_run_id, analysis_result)

    # 创建 ArtifactBundle
    bundle = ArtifactBundle(
        bundle_id=_generate_artifact_bundle_id(),
        project_id=project.id,
        data_source_id=datasource.id,
        analysis_run_id=analysis_run_id,
        bundle_type="database_analysis_pack",
        schema_version="v1",
        status="building",
        review_required=False,  # 数据库 Schema 是确定的
        risk_level="low",
        recommended_next_action="governance_pipeline",
        created_by=current_user.id,
        updated_by=current_user.id,
    )
    db.add(bundle)
    await db.flush()

    # 构建产物元数据
    producer = _build_artifact_producer(
        llm_enabled=False,  # 数据库分析不需要 LLM
        llm_scene="database_analysis",
    )

    # 构建各类产物
    response_payload = _build_database_analysis_response(
        datasource_id=datasource.id,
        project_id=project.id,
        connector_type=datasource.type,
        analysis_result=analysis_result,
        artifact_bundle=bundle,
    )

    schema_snapshot_payload = _build_database_schema_snapshot(
        datasource, project.id, bundle.bundle_id, analysis_run_id, analysis_result, producer, created_at
    )

    logical_tables_payload = _build_database_logical_tables(
        datasource, project.id, bundle.bundle_id, analysis_run_id, candidate_defs, producer, created_at
    )

    # 上传产物
    artifacts_to_upload = [
        ("database_analysis", "database_analysis.json", response_payload),
        ("schema_snapshot", "schema_snapshot.json", schema_snapshot_payload),
        ("logical_tables", "logical_tables.json", logical_tables_payload),
    ]

    uploaded_artifacts: Dict[str, Dict[str, Any]] = {}
    for artifact_type, filename, payload in artifacts_to_upload:
        uploaded = await _upload_artifact_payload(
            project_id=project.id,
            category=f"database-analysis/{datasource.id}/{bundle.bundle_id}",
            filename=filename,
            payload=payload,
        )
        uploaded_artifacts[artifact_type] = {"payload": payload, "uploaded": uploaded}
        db.add(ArtifactItem(
            bundle_id=bundle.id,
            artifact_type=artifact_type,
            artifact_version="v1",
            storage_uri=uploaded["url"],
            content_hash=uploaded["content_hash"],
            content_size=uploaded["content_size"],
            mime_type="application/json",
            inline_summary={
                "artifact_type": artifact_type,
                "analysis_run_id": analysis_run_id,
            },
        ))

    # 创建 manifest
    manifest_payload = {
        **_build_artifact_common_fields(
            artifact_type="artifact_manifest",
            bundle_id=bundle.bundle_id,
            analysis_run_id=analysis_run_id,
            project_id=project.id,
            datasource=datasource,
            producer=producer,
            created_at=created_at,
        ),
        "status": "completed",
        "review_required": False,
        "risk_level": "low",
        "recommended_next_action": "governance_pipeline",
        "artifacts": {
            artifact_type: item["uploaded"]["url"]
            for artifact_type, item in uploaded_artifacts.items()
        },
        "summary": {
            "table_count": len(analysis_result.get("tables") or []),
            "relationship_count": len(analysis_result.get("relationships") or []),
            "review_required": False,
            "confirmed_candidate_count": len(candidate_defs),
            "logical_table_count": len(candidate_defs),
        },
    }

    manifest_uploaded = await _upload_artifact_payload(
        project_id=project.id,
        category=f"database-analysis/{datasource.id}/{bundle.bundle_id}",
        filename="manifest.json",
        payload=manifest_payload,
    )

    bundle.manifest_uri = manifest_uploaded["url"]
    bundle.status = "completed"

    # 创建候选表和确认表
    for candidate in candidate_defs:
        candidate_row = LogicalTableCandidate(
            project_id=project.id,
            data_source_id=datasource.id,
            bundle_id=bundle.id,
            candidate_id=candidate["candidate_id"],
            display_name=candidate["display_name"],
            sheet_name=candidate.get("sheet_name"),
            block_id=candidate.get("block_id"),
            header_config=candidate.get("header_config"),
            columns=candidate.get("columns"),
            sample_data=candidate.get("sample_data"),
            profiling_summary=candidate.get("profiling_summary"),
            semantic_hints=candidate.get("semantic_hints"),
            execution_hints=candidate.get("execution_hints"),
            diagnosis_summary=candidate.get("diagnosis_summary"),
            confidence=candidate.get("confidence", 1.0),
            review_required=False,
            status="promoted",
            rank_order=candidate.get("rank_order", 0),
            analysis_run_id=analysis_run_id,
        )
        db.add(candidate_row)
        await db.flush()

        # 创建确认表
        confirmed_table = ConfirmedLogicalTable(
            project_id=project.id,
            data_source_id=datasource.id,
            bundle_id=bundle.id,
            candidate_id=candidate["candidate_id"],
            name=candidate["display_name"],
            display_name=candidate["display_name"],
            table_type="database_table",
            columns=candidate.get("columns"),
            primary_key_fields=candidate.get("primary_keys", []),
            sample_data=candidate.get("sample_data"),
            profiling_summary=candidate.get("profiling_summary"),
            semantic_hints=candidate.get("semantic_hints"),
            execution_hints=candidate.get("execution_hints"),
            status="confirmed",
            created_by=current_user.id,
        )
        db.add(confirmed_table)

    await db.flush()
    return bundle


def _build_database_candidate_defs(
    datasource: DataSource,
    analysis_run_id: str,
    analysis_result: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """构建数据库候选表定义"""
    import uuid

    candidates: List[Dict[str, Any]] = []
    tables = analysis_result.get("tables") or []

    for idx, table in enumerate(tables):
        table_name = table.get("table_name")
        columns = table.get("columns") or []
        sample_data = table.get("sample_data") or []

        candidates.append({
            "candidate_id": f"ltc_{uuid.uuid4().hex[:12]}",
            "display_name": table_name,
            "sheet_name": None,
            "block_id": f"table_{idx + 1:02d}",
            "header_config": {
                "header_row_index": 0,
                "header_row_span": 1,
            },
            "columns": columns,
            "sample_data": sample_data[:20],  # 限制样本数据
            "profiling_summary": {
                "row_count": table.get("row_count", 0),
                "column_count": len(columns),
                "null_rate": sum(col.get("null_rate", 0) for col in columns) / len(columns) if columns else 0,
            },
            "semantic_hints": [],
            "execution_hints": {},
            "diagnosis_summary": {
                "source": "database_metadata",
                "confidence": 1.0,
            },
            "confidence": 1.0,
            "review_required": False,
            "status": "promoted",
            "rank_order": idx,
            "analysis_run_id": analysis_run_id,
            "source_table_name": table_name,
            "primary_keys": table.get("primary_keys", []),
        })

    return candidates


def _build_database_analysis_response(
    datasource_id: int,
    project_id: int,
    connector_type: str,
    analysis_result: Dict[str, Any],
    artifact_bundle: ArtifactBundle,
) -> Dict[str, Any]:
    """构建数据库分析响应"""
    return {
        "success": True,
        "status": "completed",
        "source_type": "database",
        "datasource_type": connector_type,
        "datasource_id": datasource_id,
        "project_id": project_id,
        "bundle_id": artifact_bundle.bundle_id,
        "analysis_run_id": artifact_bundle.analysis_run_id,
        "tables": analysis_result.get("tables") or [],
        "relationships": analysis_result.get("relationships") or [],
        "statistics": analysis_result.get("statistics") or {},
        "review": {
            "required": False,
            "reasons": [],
        },
    }


def _build_database_schema_snapshot(
    datasource: DataSource,
    project_id: int,
    bundle_id: str,
    analysis_run_id: str,
    analysis_result: Dict[str, Any],
    producer: Dict[str, Any],
    created_at: str,
) -> Dict[str, Any]:
    """构建数据库 Schema 快照"""
    from app.api.data_access import _build_artifact_common_fields

    tables = analysis_result.get("tables") or []

    return {
        **_build_artifact_common_fields(
            artifact_type="schema_snapshot",
            bundle_id=bundle_id,
            analysis_run_id=analysis_run_id,
            project_id=project_id,
            datasource=datasource,
            producer=producer,
            created_at=created_at,
        ),
        "structure": {
            "tables": [
                {
                    "table_name": table.get("table_name"),
                    "columns": table.get("columns") or [],
                    "primary_keys": table.get("primary_keys") or [],
                    "row_count": table.get("row_count", 0),
                }
                for table in tables
            ],
            "relationships": analysis_result.get("relationships") or [],
        },
        "summary": {
            "total_tables": len(tables),
            "total_columns": sum(len(t.get("columns") or []) for t in tables),
            "total_relationships": len(analysis_result.get("relationships") or []),
        },
    }


def _build_database_logical_tables(
    datasource: DataSource,
    project_id: int,
    bundle_id: str,
    analysis_run_id: str,
    candidate_defs: List[Dict[str, Any]],
    producer: Dict[str, Any],
    created_at: str,
) -> Dict[str, Any]:
    """构建数据库逻辑表定义"""
    from app.api.data_access import _build_artifact_common_fields

    return {
        **_build_artifact_common_fields(
            artifact_type="logical_tables",
            bundle_id=bundle_id,
            analysis_run_id=analysis_run_id,
            project_id=project_id,
            datasource=datasource,
            producer=producer,
            created_at=created_at,
        ),
        "candidates": candidate_defs,
        "summary": {
            "total_candidates": len(candidate_defs),
            "auto_confirmed": len(candidate_defs),
        },
    }
