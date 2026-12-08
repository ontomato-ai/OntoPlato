"""阶段性本体发布的检查策略。执行数据同步使用自己的就绪度判定。"""

INSTANCE_IDENTITY_ADVISORY_CODES = frozenset({
    "missing_identity_rule",
    "invalid_platform_identity",
    "non_deterministic_identity_rule",
    "invalid_identity_source_key_mappings",
    "identity_source_schema_not_found",
    "identity_source_schema_ambiguous",
    "identity_source_schema_unavailable",
    "identity_source_field_not_found",
    "identity_expression_field_not_found",
    "identity_source_data_unavailable",
    "empty_materialized_identity",
    "conflicting_materialized_identity",
    "constant_materialized_identity",
    "identity_field_mapping_out_of_sync",
})

PUBLISH_ADVISORY_CODES = INSTANCE_IDENTITY_ADVISORY_CODES | frozenset({
    "source_schema_recognition_incomplete",
    "source_field_coverage_incomplete",
    "source_field_unresolved_mass",
    "mapping_coverage_incomplete",
    "identity_contract_changed",
    "missing_domains",
    "unassigned_entities",
    "empty_domain",
    "missing_attributes",
    "entity_without_attributes",
    "entity_identity_source_issues",
    "generated_identity_attribute_upgrade_required",
    "mapping_source_scan_mismatch",
    "mapping_source_scan_ambiguous",
    "competing_composition_mapping_sources",
    "relationship_materialization_driver_missing",
    "relationship_endpoint_identity_missing",
    "relationship_endpoint_identity_mismatch",
    "relationship_definition_binding_pending",
    "relationship_binding_refresh_required",
    "relationship_cardinality_conflict",
    "missing_field_mappings",
    "relationship_materialization_not_validated",
    "relationship_materialization_data_blocked",
    "semantic_only_evidence_missing",
    "isolated_entity_needs_closure_decision",
    "isolated_entity_closure_action_pending",
    "isolated_entity_closure_required",
    "source_backed_attribute_without_field_mapping",
    "mapping_ir_missing",
    "missing_ready_mapping_rules",
    "mapping_rule_dry_run_required",
    "mapping_rule_dry_run_failed",
    "mapping_rule_dry_run_provenance_unverified",
    "questions_not_fully_validated",
})


def is_publish_advisory(code: object) -> bool:
    return str(code or "").strip().lower() in PUBLISH_ADVISORY_CODES


PUBLISH_ADVISORY_GUIDANCE = {
    "source_schema_recognition_incomplete": "可按需接入这些来源。当前本体可以先发布。",
    "source_field_coverage_incomplete": "只需建模本阶段需要的源字段。其余字段可以保留，稍后按需处理。",
    "unassigned_entities": "可按需使用业务域组织对象。",
    "relationship_materialization_not_validated": "运行来源关系校验，查看样本端点、连接覆盖和基数冲突。无需配置同步目标。",
    "semantic_only_evidence_missing": "只表达语义的关系可以直接发布，说明依据可按需补充。",
    "isolated_entity_closure_required": "可以保留当前对象。合并、转属性或移除可在后续建模时处理。",
    "source_backed_attribute_without_field_mapping": "可先保留属性定义。需要从来源填充数据时再绑定字段。",
    "mapping_ir_missing": "需要同步属性数据时，可补齐对应的执行规则。",
    "entity_identity_source_issues": "可先发布对象定义。需要写入对象实例时，在「对象身份与来源」选择能唯一识别来源记录的字段。",
    "identity_contract_changed": "需要同步此版本时，请先确认历史 ID 的处理方式。",
    "generated_identity_attribute_upgrade_required": "需要写入该对象的实例时，请按当前对象身份更新唯一标识生成规则。",
    "mapping_source_scan_mismatch": "如需同步该属性，请核对取值表与对象身份主表。跨表取值可通过主表键查表，或先合成数据集。",
    "mapping_source_scan_ambiguous": "如需同步该属性，请指定正确的数据源和完整表名。",
    "competing_composition_mapping_sources": "如需同步该属性，请确定其取值来源并解除冲突映射。",
    "relationship_endpoint_identity_mismatch": "需要写入关系实例时，请先补齐两端对象的唯一标识。",
    "relationship_materialization_driver_missing": "需要写入关系实例时，请补齐关联字段。",
    "relationship_definition_binding_pending": "需要写入关系实例时，请补齐来源绑定，保留当前的关系定义。",
    "mapping_rule_dry_run_required": "需要验证映射的执行效果时，可按需运行样本检查。",
    "questions_not_fully_validated": "可按需验证业务问题的可回答性。",
}


def publish_advisory_guidance(code: str) -> str:
    return PUBLISH_ADVISORY_GUIDANCE.get(code, "当前本体可以先发布。可根据后续建模或同步的需要处理。")
