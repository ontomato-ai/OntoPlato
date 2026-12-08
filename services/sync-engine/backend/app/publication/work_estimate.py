"""Read-only work estimate for the frozen mapping plan, per target scope."""
from app.pipeline.mapping_ir import MappingIRExecutor
from app.pipeline.orchestrator import PipelineScopeContractError, resolve_pipeline_scope


def estimate_mapping_work(plan, data_scope, skips, *, incremental=False, include_related=True):
    empty = {"status": "unavailable", "basis": "frozen_plan", "estimated_source_rows": None,
             "estimated_cold_model_calls": None, "estimated_warm_model_calls": None}
    if not plan or not data_scope.get("available"):
        return empty
    classes = data_scope.get("effective_selected_classes") or []
    if not classes:
        return {**empty, "status": "empty_scope", "estimated_source_rows": 0,
                "estimated_cold_model_calls": 0, "estimated_warm_model_calls": 0}
    try:
        scope = resolve_pipeline_scope(plan, {
            "selected_classes": classes, "class_row_limits": data_scope.get("class_row_limits") or {},
            "include_related_classes": include_related,
        }, skips)
        # Lookup contents affect values, not inference groups. Compile the shape only;
        # estimation never reads dictionaries, runs transformations or opens a target.
        executor = MappingIRExecutor(plan, enabled_classes=scope["enabled_classes"],
            relation_scope_classes=scope["relation_scope_classes"],
            skipped_class_names=set(skips.get("classes") or ()),
            skipped_relationship_keys=set(skips.get("relationships") or ()) | set(scope["skipped_api_relations"])
                                      | set(scope.get("skipped_relationship_keys") or ()),
            skipped_rule_targets={(cls, field) for cls, fields in (skips.get("class_attributes") or {}).items() for field in fields},
            lookup_resolver=lambda *args, **kwargs: {})
        scans = []
        for source in plan.get("sources") or []:
            scan = source["scan_id"]
            if scan in scope["skipped_scan_ids"]:
                continue
            objects = executor.object_names_for_scan(scan)
            relations = executor.materializing_relationship_keys({scan})
            if not objects and not relations:
                continue
            count = source.get("row_count")
            cap = scope["scan_row_limits"].get(scan)
            rows = None if count is None or incremental else max(0, int(count))
            if cap and rows is not None:
                rows = min(rows, cap)
            groups = executor.inference_group_count_for_scan(scan)
            cold_calls = None if rows is None else groups * rows
            prepared = source.get("prepared_extraction")
            scans.append({
                "scan_id": scan, "estimated_rows": rows, "row_limit": cap,
                "model_groups_per_row": groups, "cold_calls": cold_calls if groups else 0,
                "object_candidates_before_dedup": rows * len(objects) if rows is not None else None,
                "object_types": len(objects), "relation_types": len(relations),
                "object_names": objects, "relationship_keys": relations,
                "prepared_extraction": prepared,
            })
    except (KeyError, TypeError, ValueError, PipelineScopeContractError) as exc:
        return {**empty, "reason": "plan_not_estimable", "detail": str(exc)[:240]}
    def total(field):
        return sum(row[field] for row in scans) if all(row[field] is not None for row in scans) else None

    return {"status": "estimated", "basis": "incremental_window" if incremental else "frozen_plan_source_counts",
            "estimated_source_rows": total("estimated_rows"), "estimated_cold_model_calls": total("cold_calls"),
            "estimated_warm_model_calls": 0, "warm_condition": "all_successful_results_reusable",
            "estimated_object_candidates": total("object_candidates_before_dedup"),
            "estimated_relations": None if any(row["relation_types"] for row in scans) else 0,
            "model_group_count": sum(row["model_groups_per_row"] for row in scans),
            "prepared_result_versions": len({fingerprint for row in scans
                                            if (fingerprint := (row["prepared_extraction"] or {}).get("result_fingerprint"))}),
            "prepared_results_without_fingerprint": sum(1 for row in scans if row["prepared_extraction"] is not None
                                                       and not row["prepared_extraction"].get("result_fingerprint")),
            "calls_exclude": ["retries", "skipped_empty_inputs"],
            "projected_counts_require": "identity_deduplication_and_relationship_join",
            "scan_count": len(scans), "scans": scans}
