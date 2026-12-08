"""LangGraph orchestration skeleton for durable quality runs."""

from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph


QUALITY_GRAPH_NODE_KEYS = (
    "create_quality_run",
    "resolve_scope_and_revision",
    "load_schema_constraints",
    "compile_check_plan",
    "fanout_table_or_partition_scans",
    "persist_metric_batches",
    "materialize_failure_locators",
    "evaluate_quality_gate",
    "build_report_artifacts",
    "optional_summary_generation",
    "complete_quality_run",
)


class QualityGraphState(TypedDict, total=False):
    run_id: str
    project_id: int
    datasource_id: int
    source_revision: str
    schema_revision: str
    check_plan_digest: str
    partition_refs: list[dict[str, Any]]
    metric_refs: list[str]
    locator_refs: list[str]
    progress: dict[str, Any]
    error: dict[str, Any]
    quality_result: dict[str, Any]
    fact_summary: dict[str, Any]
    assembled_result: dict[str, Any]
    persisted_result: dict[str, Any]
    profile_status: str
    assemble_status: str
    persist_status: str
    profile_success: bool
    profile_complete: bool
    assemble_success: bool
    persist_success: bool


def build_quality_graph(*, scan_node=None):
    """Build the graph with an injected scan node for worker execution/tests."""

    builder = StateGraph(QualityGraphState)
    for node_key in QUALITY_GRAPH_NODE_KEYS:
        implementation = scan_node if node_key == "fanout_table_or_partition_scans" and scan_node is not None else _passthrough_node
        builder.add_node(node_key, implementation)
    builder.add_edge(START, QUALITY_GRAPH_NODE_KEYS[0])
    for current, following in zip(QUALITY_GRAPH_NODE_KEYS, QUALITY_GRAPH_NODE_KEYS[1:]):
        builder.add_edge(current, following)
    builder.add_edge(QUALITY_GRAPH_NODE_KEYS[-1], END)
    return builder.compile()


def _passthrough_node(state: QualityGraphState) -> dict[str, Any]:
    return dict(state)


__all__ = ["QUALITY_GRAPH_NODE_KEYS", "QualityGraphState", "build_quality_graph"]
