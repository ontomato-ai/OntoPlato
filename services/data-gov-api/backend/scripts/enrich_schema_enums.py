"""一次性批量补齐 schema.json 裸枚举的 description（值→中文语义）。

对齐 DSH：参数/枚举语义由 schema 承载，模型按 args_schema 自己写参数，
不依赖 TOOL.md 全文或 Skill 硬编码。运行后请重跑 test_registered_tool_contracts。
"""

import json
from pathlib import Path

# 全局 值→中文语义 映射（覆盖所有枚举值；同名值用通用语义）
SEMANTICS = {
    # 通用
    "text": "文本",
    "number": "数字",
    "date": "日期",
    "timestamp": "时间戳",
    "boolean": "布尔",
    "full": "全量",
    "sample": "抽样",
    "include": "包含",
    "exclude": "排除",
    "inherit": "继承",
    "datasource": "数据源",
    "table": "表",
    "field": "字段",
    "action": "动作",
    "function": "函数",
    "create": "创建",
    "edit": "编辑",
    "confirm": "确认",
    "reject": "拒绝",
    "update": "更新",
    "delete": "删除",
    "from": "起点",
    "to": "终点",
    "strong": "强",
    "medium": "中",
    "weak": "弱",
    "all": "全部",
    "from_source": "沿用来源列",
    # 字段语义类型 family
    "identifier": "标识符（数字 ID/编码）",
    "numeric": "数值（可计算金额/数量/比例）",
    # 数据质量维度
    "completeness": "完整性",
    "accuracy": "准确性",
    "consistency": "一致性",
    "uniqueness": "唯一性",
    "validity": "有效性",
    "identifiability": "可标识性",
    # 记忆
    "episodic": "情景记忆",
    "semantic": "语义记忆",
    "procedural": "过程记忆",
    # 记忆维度
    "system": "系统级",
    "project": "项目级",
    "user": "用户级",
    "session": "会话级",
    "case": "案例级",
    # 问数/知识资产类型
    "term": "问数术语",
    "rule": "问数规则",
    "object": "对象",
    "attribute": "属性",
    "relation": "关系",
    "flow": "流程",
    "metric": "指标",
    "code_set": "码表",
    "quality_constraint": "质量约束",
    "scenario": "场景",
    # 关系强度
    "one_to_one": "一对一",
    "one_to_many": "一对多",
    "many_to_one": "多对一",
    "many_to_many": "多对多",
    # 过滤运算符
    "eq": "等于",
    "not_eq": "不等于",
    "is_null": "为空",
    "is_not_null": "不为空",
    # 依据来源类型
    "business_rule": "业务规则",
    "source_document": "来源文档",
    "user_instruction": "用户指令",
    "schema_constraint": "Schema 约束",
    "mapping_standard": "映射标准",
    # 问数/交互
    "single_choice": "单选",
    "multiple_choice": "多选",
    # 映射类型
    "direct": "直接映射",
    "identity": "身份映射",
    "type_cast": "类型转换",
    "date_format": "日期格式",
    "null_normalize": "空值归一化",
    # 本体对象决策
    "core_object": "核心对象",
    "event_or_fact_object": "事件/事实对象",
    "enum_dictionary_merge": "枚举字典合并",
    "attribute_extension": "属性扩展",
    "relationship_evidence_only": "仅关系依据",
    "technical_ignore": "技术性忽略",
    # 能力类型
    # 本体身份策略
    "single_table": "单表",
    "multi_table_merge": "多表合并",
    "table_split": "表拆分",
    "composite_key": "复合键",
    "surrogate_or_hash": "代理键或哈希",
    "document_concept": "文档概念",
    # 物化状态
    "not_required": "不需要物化",
    "pending": "待验证",
    "validated": "已验证",
    "blocked": "阻断",
    "stale": "失效",
    "confirmed": "已确认",
    "rejected": "已拒绝",
    # 派生产物类型
    "field_mappings": "字段映射",
    "data_mapping_rules": "数据映射规则",
    "modeling_reports": "建模报告",
    "quality_findings": "质量发现",
    "validation_reports": "验证报告",
    "graph_layouts": "图谱布局",
    # 语义证据计划 kind
    "column_display_names": "列展示名",
    "column_semantic_descriptions": "列语义描述",
    # 重试触发
    "model_error": "模型错误",
    "timeout": "超时",
    "invalid_json": "非法 JSON",
    "validation_error": "校验错误",
    # 质量调查类型
    "key_candidate": "候选键",
    "functional_dependency": "函数依赖",
    "grain_uniqueness": "粒度唯一性",
    "referential_integrity": "引用完整性",
    "join_cardinality": "连接基数",
    "domain_distribution": "值域分布",
    "value_pattern": "值模式",
    "temporal_consistency": "时序一致性",
    "text_profile": "文本画像",
    # 知识证据类型
    "object_boundary": "对象边界",
    "attribute_semantics": "属性语义",
    "relationship_semantics": "关系语义",
    "rule_explanation": "规则解释",
    "domain_semantics": "业务域语义",
    "conflict_resolution": "冲突解决",
    # 枚举合并决策
    "merge_to_attribute": "合并为属性",
    "keep_as_object": "保留为对象",
    "defer_insufficient_evidence": "依据不足暂缓",
    "reject_not_enum": "非枚举拒绝",
    # 依据范围
    "declared_domain": "已声明值域",
    "code_mapping": "编码映射",
    "observed_sample": "观测样本",
    "none": "无",
    # 孤立对象收口决策
    "merge_into_existing_object": "并入现有对象",
    "convert_to_attribute_or_enum": "转为属性或枚举",
    "convert_to_fact_object": "转为事实对象",
    "keep_as_independent_master": "保留为独立主数据",
    "defer_candidate": "候选暂缓",
    "reject_candidate": "拒绝候选",
    # 独立判定依据
    "stable_identity": "稳定身份",
    "independent_lifecycle": "独立生命周期",
    "independent_maintenance": "独立维护",
    "business_question_anchor": "业务问题锚点",
    "cross_object_master_data": "跨对象主数据",
    # 依据来源检查项
    "schema": "Schema",
    "samples": "样本",
    "knowledge": "知识",
    "business_questions": "业务问题",
    "source_documents": "来源文档",
    # 本体操作
    "rename_entity": "重命名对象",
    "update_entity": "更新对象",
    "delete_entity": "删除对象",
    "rename_attribute": "重命名属性",
    "update_attribute": "更新属性",
    "delete_attribute": "删除属性",
    "rename_relationship": "重命名关系",
    "update_relationship": "更新关系",
    "delete_relationship": "删除关系",
    "rename_domain": "重命名业务域",
    "update_domain": "更新业务域",
    "delete_domain": "删除业务域",
    "move_entity_to_domain": "移动对象到业务域",
    "cleanup_ontology_artifacts": "清理派生产物",
    # 行业知识操作
    "bind_pack_to_project": "绑定行业包到项目",
    "unbind_pack_from_project": "解绑行业包",
    "import_assets_to_project_knowledge": "导入资产到项目知识",
    "adopt_asset_group_to_project_knowledge": "采纳资产组到项目知识",
    "compare_project_knowledge_with_pack": "对照项目知识与行业包",
    # 建模范围变更
    # API 数据源草稿状态
    "draft": "草稿",
    "probing": "探测中",
    "ready_for_review": "待复核",
    "committed": "已提交",
    "cancelled": "已取消",
    # 合成数据
    "business_sample": "业务样本",
    "boundary_test": "边界测试",
    "mixed": "混合",
    # SQL 类型
    "varchar": "变长字符串",
    "text": "文本",
    "int": "整数",
    "bigint": "长整数",
    "double": "双精度浮点",
    "decimal": "定点数值（保留标度）",
    "date": "日期",
    "timestamp": "时间戳",
    "boolean": "布尔",
    # 关系候选状态
    # 候选评审状态
}


def describe_enum(values):
    """把枚举值列表转成 '值=语义；值=语义' 的紧凑 description。"""
    parts = []
    for value in values:
        text = str(value).strip()
        if not text:
            continue
        meaning = SEMANTICS.get(text, "")
        parts.append(f"{text}={meaning}" if meaning else text)
    return "；".join(parts)


def add_descriptions(schema):
    """递归给裸枚举字段补 description（原地改）。"""
    if isinstance(schema, dict):
        if isinstance(schema.get("enum"), list) and len(schema["enum"]) > 1 and not schema.get("description"):
            schema["description"] = describe_enum(schema["enum"])
        for key in ("properties", "$defs"):
            child = schema.get(key)
            if isinstance(child, dict):
                for sub in child.values():
                    add_descriptions(sub)
        items = schema.get("items")
        if isinstance(items, (dict, list)):
            add_descriptions(items)
        for key in ("oneOf", "anyOf"):
            variants = schema.get(key)
            if isinstance(variants, list):
                for item in variants:
                    add_descriptions(item)
    elif isinstance(schema, list):
        for item in schema:
            add_descriptions(item)


def main():
    tools_root = Path("tools")
    changed = 0
    for tool_dir in sorted(tools_root.iterdir()):
        if not tool_dir.is_dir() or tool_dir.name.startswith("_"):
            continue
        p = tool_dir / "schema.json"
        if not p.exists():
            continue
        schema = json.loads(p.read_text(encoding="utf-8"))
        before = json.dumps(schema, ensure_ascii=False, sort_keys=True)
        add_descriptions(schema)
        after = json.dumps(schema, ensure_ascii=False, sort_keys=True)
        if before != after:
            p.write_text(json.dumps(schema, ensure_ascii=False, indent=2), encoding="utf-8")
            changed += 1
            print(f"  updated {tool_dir.name}")
    print(f"\nTOTAL updated schema.json: {changed}")


if __name__ == "__main__":
    main()
