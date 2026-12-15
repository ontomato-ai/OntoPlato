"""数据源治理报告只读路由。"""
from .common import *

router = APIRouter()


async def _load_quality_report_artifacts(
    db: AsyncSession,
    datasource_id: int,
) -> list[dict[str, Any]]:
    """读取当前数据源最新质量报告的统一产物引用。"""
    from app.models import ArtifactBundle
    from services.quality_report_artifacts import (
        build_quality_report_artifact_ref,
        quality_report_bundle_is_materialized,
    )

    result = await db.execute(
        select(ArtifactBundle)
        .options(selectinload(ArtifactBundle.items))
        .where(
            ArtifactBundle.data_source_id == datasource_id,
            ArtifactBundle.bundle_type == "quality_report_bundle",
            ArtifactBundle.status == "completed",
        )
        .order_by(ArtifactBundle.revision.desc(), ArtifactBundle.created_at.desc())
        .limit(1)
    )
    bundle = result.scalar_one_or_none()
    if not quality_report_bundle_is_materialized(bundle):
        return []
    return [
        build_quality_report_artifact_ref(item, bundle)
        for item in sorted(
            bundle.items if bundle else [],
            key=lambda item: (item.artifact_type or "", item.id),
        )
        if item.is_latest
    ]


@router.get("/sources/{datasource_id}/analysis")
async def get_source_analysis_result(
    datasource_id: int,
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """获取数据源最新治理报告。

    新 Harness 架构下，本接口只读取已落库的质量报告或历史治理产物；
    分析、结构识别和知识提取执行统一走 AI 工作台 Harness Agent。
    """
    try:
        from app.models import ArtifactBundle, QualityReport

        quality_artifacts = await _load_quality_report_artifacts(db, datasource_id)

        qr_result = await db.execute(
            select(QualityReport)
            .where(QualityReport.datasource_id == datasource_id)
            .order_by(QualityReport.created_at.desc())
            .limit(1)
        )
        quality_report = qr_result.scalar_one_or_none()

        if quality_report:
            # 兼容在统一产物协议接入前生成的历史报告：首次查看时只做确定性
            # 文件物化，不重新执行质量分析，也不改变报告事实本身。
            if not quality_artifacts and quality_report.project_id:
                try:
                    from services.quality_report_artifacts import refresh_latest_quality_report_artifacts

                    await refresh_latest_quality_report_artifacts(
                        db,
                        project_id=int(quality_report.project_id),
                        datasource_id=int(datasource_id),
                    )
                    quality_artifacts = await _load_quality_report_artifacts(db, datasource_id)
                except Exception as exc:
                    logger.warning(
                        "历史质量报告产物补齐失败 datasource_id=%s: %s",
                        datasource_id,
                        exc,
                    )
            report_data = quality_report.report_data or {}
            summary = quality_report.summary or {}
            return BaseResponse.ok(data={
                "status": "completed",
                "report_type": "data_quality_assessment",
                "datasource_id": datasource_id,
                "report_id": quality_report.report_id,
                "overall_score": quality_report.overall_score,
                "quality_score": quality_report.overall_score,
                "quality_level": quality_report.quality_level or "unknown",
                "dimension_scores": quality_report.dimension_scores or {},
                "summary": summary,
                "tables": report_data.get("tables") or [],
                "issues": quality_report.issues or [],
                "recommendations": report_data.get("recommendations") or [],
                "artifacts": quality_artifacts,
                "completed_at": quality_report.completed_at.isoformat() if quality_report.completed_at else None,
                "llm_diagnosis_count": report_data.get("llm_diagnosis_count", 0),
                "trigger_source": report_data.get("trigger_source") or summary.get("metric_source") or "harness_agent",
                "_source": "quality_reports",
            })

        # 查询最新的 ArtifactBundle（历史治理产物；仅在没有 QualityReport 时回退）
        result = await db.execute(
            select(ArtifactBundle)
            .where(ArtifactBundle.data_source_id == datasource_id)
            .order_by(ArtifactBundle.created_at.desc())
            .limit(1)
        )
        bundle = result.scalar_one_or_none()

        if bundle and bundle.summary:
            s = bundle.summary

            return BaseResponse.ok(data={
                "status": "completed",

                # 基础信息
                "datasource_id": datasource_id,
                "bundle_id": bundle.bundle_id,
                "completed_at": bundle.created_at.isoformat() if bundle.created_at else None,

                # Sheet 识别结果（历史治理产物）
                "valid_sheets": s.get("valid_sheets", []),
                "rejected_sheets": s.get("rejected_sheets", []),
                "sheet_identification_confidence": s.get("sheet_identification_confidence", 0),

                # 数据区域定位（历史治理产物）
                "data_regions": s.get("data_regions", []),
                "data_region_confidence": s.get("data_region_confidence", 0),

                # 语义推断（历史治理产物）
                "semantic_types": s.get("semantic_types", []),
                "semantic_coverage": s.get("semantic_coverage", 0),
                "semantic_context_summary": s.get("semantic_context_summary", {}),

                # 质量评估
                "quality_score": s.get("quality_score", s.get("overall_score", 0)),
                "overall_score": s.get("quality_score", 0),
                "quality_level": s.get("quality_level", "unknown"),
                "quality_reasoning": s.get("quality_reasoning", ""),
                "dimension_scores": s.get("dimension_scores", {}),

                # 问题清单
                "issues": s.get("issues", []),
                "artifacts": quality_artifacts,
                "llm_diagnosis_count": s.get("llm_diagnosis_count", 0),

                # 表结构
                "tables": s.get("tables", []),

                # 历史运行轨迹信息
                "iterations": s.get("iterations", 0),
                "max_iterations": s.get("max_iterations", 3),

                # 诊断详情
                "format_diagnosis": s.get("format_diagnosis", {}),
                "semantic_inference": s.get("semantic_inference", {}),

                # 置信度汇总
                "confidence_summary": {
                    "diagnosis_confidence": s.get("diagnosis_confidence", 0),
                    "semantic_confidence": s.get("semantic_confidence", 0),
                    "sheet_identification_confidence": s.get("sheet_identification_confidence", 0),
                    "data_region_confidence": s.get("data_region_confidence", 0),
                },
            })

        return BaseResponse.ok(data={
            "status": "pending",
            "datasource_id": datasource_id,
            "overall_score": 0,
            "quality_level": "unknown",
            "dimension_scores": {},
            "tables": [],
            "issues": [],
            "artifacts": [],
            "message": "尚未生成治理报告。请通过 AI 工作台执行数据质量评估或结构识别任务。",
        })
    except Exception as e:
        logger.error(f"获取源分析结果失败: {e}")
        return BaseResponse.ok(data={
            "status": "pending",
            "overall_score": 0,
            "quality_level": "unknown",
            "dimension_scores": {},
            "tables": [],
            "issues": [],
            "artifacts": [],
            "summary": {"message": f"获取失败: {str(e)}"},
        })


