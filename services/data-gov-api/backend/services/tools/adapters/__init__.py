"""当前 Harness Tool adapters 的功能域集中导出。"""

from __future__ import annotations

# ── 共享 helpers ──
from services.tools.adapters._helpers import (
    _DOMAIN_COLOR_PALETTE,
    _WEAK_RELATION_NAMES,
    _DOCUMENT_SOURCE_TYPE,
    _DOCUMENT_MODELING_BATCH_CHARS,
    _DOCUMENT_MODELING_BATCH_CHUNKS,
    # Prompt / 格式化
    _model_source_table_names,
    _format_knowledge_context_block,
    _format_document_knowledge_items_block,
    _format_ontology_evidence_block,
    _format_relationship_verification_block,
    _format_batch_ontology_evidence_block,
    _source_fields_by_table,
    # 会话 / 文档
    _format_prior_model_context_block,
    _format_current_model_context_block,
    _format_validation_feedback_block,
    _source_table_key,
    _is_document_source_type,
    _document_evidence_items_from_payload,
    _document_chunks_for_modeling,
    _split_document_chunks_for_modeling,
    _document_identity_rule,
    _normalize_document_entities,
    _dedupe_document_entities,
    _parse_json_list_or_object,
    # Identity
    _mark_identity_attributes,
    _target_table_matches,
    _conversation_pk,
    # 本体工具 builders
    _format_tool_status_summary,
    _ontology_summary,
    _ontology_artifacts,
    _ontology_model_patch,
    _build_ontology_tool_result,
)
# ── 数据接入 ──
from services.tools.adapters.data_access import (
    adapter_test_connection,
    adapter_preview_data,
    adapter_fetch_schemas,
    adapter_profile_relationship_candidates,
    adapter_list_relationship_candidate_reviews,
    adapter_resolve_relationship_candidate_reviews,
    adapter_fetch_datasources,
    adapter_list_schema_changes,
    adapter_read_source_change_proposal,
    adapter_preview_source_change_impact,
    adapter_approve_source_change_proposal,
    adapter_analyze_structure,
    adapter_materialize_file_rows,
    adapter_delete,
    adapter_apply_datasource_operations,
    adapter_manage_source_data,
)

from services.tools.adapters.api_source_onboarding import (
    adapter_read_api_source_draft,
    adapter_read_api_contract_material,
    adapter_create_api_source_draft,
    adapter_update_api_source_draft,
    adapter_request_api_credentials,
    adapter_probe_api_source,
    adapter_validate_api_source_draft,
    adapter_commit_api_source_draft,
    adapter_discover_mcp_server,
    adapter_call_mcp_tool,
)

# ── 文档源解析 ──
from services.tools.adapters.document_source import (
    adapter_parse_document_source,
)

# ── 源分析产物 ──
from services.tools.adapters.source_analysis import (
    adapter_write_artifact,
)

# ── 诊断 / 质量检查 ──
from services.tools.adapters.diagnostics import (
    adapter_run_quality_check,
    adapter_search_memory,
)

# ── 知识 / 记忆检索 ──
from services.tools.adapters.knowledge import (
    adapter_load_knowledge_extraction_input,
    adapter_read_knowledge,
    adapter_inspect_document_extraction_coverage,
    adapter_sample_records,
    adapter_search_artifacts,
    adapter_run_distribution_analysis,
    adapter_save_knowledge_candidates,
    adapter_finalize_knowledge_extraction,
)

# ── 业务流程定向增删改查（大流程分页读取 + 更新后自动沉淀候选）──
from services.tools.adapters.knowledge_flow import (
    adapter_manage_business_flow,
)

from services.tools.adapters.structured_facts import (
    adapter_query_structured_facts,
)

from services.tools.adapters.industry_knowledge import (
    adapter_read_industry_knowledge_context,
    adapter_list_industry_knowledge_packs,
    adapter_apply_industry_knowledge_operations,
    adapter_generate_industry_knowledge_pack,
)

from services.tools.adapters.attachment import (
    adapter_list_project_documents,
    adapter_register_file,
    adapter_register_as_knowledge_asset,
)

# ── 本体建模（子包） ──
from services.tools.adapters.ontology import (
    adapter_assign_entities_to_domains,
    adapter_commit_ontology_change_set,
    adapter_commit_ontology_modeling_plan,
    adapter_export_ontology_snapshot,
    adapter_get_ontology_entity_detail,
    adapter_get_ontology_evidence_analysis,
    adapter_get_ontology_modeling_report,
    adapter_get_ontology_summary,
    adapter_get_ontology_modeling_source_evidence,
    adapter_get_ontology_modeling_decision_feedback,
    adapter_list_ontology_relationships,
    adapter_list_business_questions,
    adapter_save_business_questions,
    adapter_search_question_support_paths,
    adapter_list_ontology_domains,
    adapter_list_unassigned_entities,
    adapter_persist_ontology_modeling_report,
    adapter_persist_ontology_evidence_analysis,
    adapter_persist_ontology_quality_findings,
    adapter_search_ontology_entities,
    adapter_upsert_ontology_attributes,
    adapter_upsert_ontology_domains,
    adapter_upsert_ontology_entities,
    adapter_upsert_ontology_relationships,
    adapter_validate_ontology_against_questions,
    adapter_verify_relationship_candidates,
    adapter_save_ontology_field_mappings,
    adapter_batch_compile_mapping_rules,
    adapter_batch_compile_field_mappings,
    adapter_generate_mapping_rule_canvas,
    adapter_align_ontology_knowledge_evidence,
    adapter_save_ontology_knowledge_references,
    adapter_save_ontology_question_references,
    adapter_check_ontology_field_coverage,
    adapter_check_ontology_publish_readiness,
    adapter_audit_auto_generated_artifacts,
    adapter_repair_auto_generated_artifacts,
    adapter_validate_ontology_identity_rules,
    adapter_validate_ontology_relationships,
    adapter_validate_ontology_modeling_completion,
    adapter_preview_ontology_change_impact,
    adapter_apply_ontology_operations,
    adapter_apply_modeling_scope_operations,
    adapter_preview_modeling_scope_change,
    adapter_adjust_modeling_scope,
    adapter_dispose_ontology_issue,
)

from services.tools.adapters.data_quality import (
    adapter_start_quality_run,
    adapter_assemble_quality_report,
    adapter_persist_quality_report,
    adapter_profile_quality_completeness,
    adapter_profile_quality_uniqueness,
    adapter_profile_quality_validity,
    adapter_profile_data_quality,
    adapter_investigate_data_quality,
    adapter_read_quality_report,
    adapter_apply_quality_report_operations,
    adapter_configure_quality_identity,
    adapter_resolve_quality_findings,
)
from services.tools.adapters.data_mapping import (
    adapter_inspect_mapping_context,
    adapter_apply_mapping_operations,
)

from services.tools.adapters.ontology_generation import (
    adapter_get_ontology_generation_context,
    adapter_validate_ontology_attribute_contract,
    adapter_validate_ontology_generation_contract,
    adapter_generate_sample_data,
    adapter_validate_synthetic_data,
    adapter_commit_ontology_revision,
)

from services.tools.adapters.ontology_release import (
    adapter_list_ontology_release_candidates,
    adapter_create_ontology_release_candidate,
    adapter_refresh_ontology_release_validation,
    adapter_publish_ontology_version,
    adapter_rollback_ontology_version,
)

from services.tools.adapters.ontology_capability_design import (
    adapter_draft_ontology_capability,
    adapter_read_ontology_capability_draft,
    adapter_validate_ontology_capability,
    adapter_save_ontology_capability_draft,
)

# ── 问数语义 Tool Adapters ──
from services.tools.adapters.analytics_semantics import (
    adapter_load_analytics_semantic_context,
    adapter_apply_analytics_semantic_operations,
    adapter_search_analytics_semantics,
    adapter_validate_question_semantics,
)

# ── 工作区 Tool Adapters ──
from services.tools.adapters.workspace import (
    adapter_register_workspace_file,
)

# ── 结构归一化 Tool Adapters（AI 整理文件 → 确定性模板导入）──
from services.tools.adapters.structure_normalization_adapters import (
    adapter_import_normalized_workbook,
    adapter_inspect_workbook,
)
from services.tools.adapters.prepared_table_adapters import adapter_import_prepared_tables

# ── SQL dump Tool Adapters（检查 dump → 确定性导入结构与行）──
from services.tools.adapters.sql_dump_adapters import (
    adapter_import_sql_dump,
    adapter_inspect_sql_dump,
)

# ── 通用 Harness Tool Adapters ──
from services.tools.adapters.harness_tools import (
    adapter_ask,
    adapter_job,
    adapter_reflect,
    adapter_refresh_workbench_view,
    adapter_render_mermaid,
    adapter_recall,
    adapter_retain,
    adapter_manage_memory,
    adapter_resolve,
    adapter_resolve_ui_navigation,
)

from services.tools.adapters.context_access import (
    adapter_read_artifact,
    adapter_read_execution_context,
)
