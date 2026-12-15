"""工具分类配置

根据工具的执行特点和展示需求，将工具分为三类：
- quick: 快速工具（< 3秒），结果确定，默认折叠
- llm_analysis: LLM 分析工具（10-30秒），输出 Markdown 分析过程，默认展开
- code_execution: 代码执行工具，生成文件，显示执行摘要
"""

from typing import Literal

ToolCategory = Literal["quick", "llm_analysis", "code_execution"]

# 工具分类配置
TOOL_CATEGORIES: dict[str, list[str]] = {
    "quick": [
        # 数据源相关
        "fetch_datasources",
        "fetch_schemas",
        "list_tables",
        "describe_table",

        # 工作区相关
        "ws_list_datasources",
        "ws_get_datasource",

        # 查询相关
        "query_data",
        "preview_data",
        "profile_data_quality",
        "apply_quality_report_operations",
        "inspect_mapping_context",
        "apply_mapping_operations",
        "load_knowledge_extraction_input",
        "read_knowledge",
        "save_knowledge_candidates",
        "manage_business_flow",
        "finalize_knowledge_extraction",
        "apply_datasource_operations",
        "search_question_support_paths",
        "check_ontology_field_coverage",
        "validate_ontology_modeling_completion",
        "assign_entities_to_domains",
        "persist_ontology_modeling_report",
        "commit_ontology_change_set",
        "validate_ontology_attribute_contract",
        "validate_ontology_generation_contract",
        "generate_sample_data",
        "validate_synthetic_data",
    ],

    "llm_analysis": [
        "ontology_modeling",
        "parse_document_source",
    ],

    "code_execution": [
        "run_script",

        # 文件生成
        "generate_m3_schema",
        "generate_jsonrule",

        # 数据导出
        "export_to_excel",
        "export_to_csv",

        # 代码生成
        "generate_sql",
        "generate_python_code",
    ],
}


def get_tool_category(tool_key: str) -> ToolCategory:
    """获取工具类别

    Args:
        tool_key: 工具标识

    Returns:
        工具类别：quick / llm_analysis / code_execution
    """
    for category, tools in TOOL_CATEGORIES.items():
        if tool_key in tools:
            return category  # type: ignore

    # 默认为快速工具
    return "quick"


def is_llm_tool(tool_key: str) -> bool:
    """判断是否为 LLM 分析工具"""
    return tool_key in TOOL_CATEGORIES["llm_analysis"]


def is_code_execution_tool(tool_key: str) -> bool:
    """判断是否为代码执行工具"""
    return tool_key in TOOL_CATEGORIES["code_execution"]


def get_tool_display_config(tool_key: str) -> dict:
    """获取工具的显示配置

    Returns:
        {
            "category": "quick" | "llm_analysis" | "code_execution",
            "default_expanded": bool,
            "show_streaming": bool,
            "show_code_execution": bool,
        }
    """
    category = get_tool_category(tool_key)

    return {
        "category": category,
        "default_expanded": category == "llm_analysis",
        "show_streaming": category == "llm_analysis",
        "show_code_execution": category == "code_execution",
    }
