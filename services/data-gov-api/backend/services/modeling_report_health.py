"""Read-only modeling report projection. Evidence inventory and execution are not quality points."""

from collections import Counter

from sqlalchemy import select, func, or_, cast, case
from sqlalchemy.dialects.postgresql import JSONB

from app.models import (
    DataSource,
    TableSchema,
    ConfirmedLogicalTable,
    OntologyEntity,
    OntologyAttribute,
    OntologyRelationship,
    OntologyFieldMapping,
    OntologyKnowledgeReference,
    BusinessQuestion,
    OntologyQuestionValidation,
    OntologyModel,
)
from services.relationship_validation_evidence import (
    effective_relationship_materialization_status,
    relationship_observation_is_bound,
    RELATIONSHIP_SOURCE_VALIDATION_CONTRACT,
)
from services.modeling_report_questions import build_question_support
from services.ontology_working_copy import latest_rollback
from services.sample_evidence import digest, valid_observation
from services.sample_source_scope import scope_is_current


def _refs(value, ds=None, schema=None, table=None):
    if isinstance(value, list):
        for row in value:
            yield from _refs(row, ds, schema, table)
    elif isinstance(value, dict):
        ds = (
            value.get("datasource_id")
            or value.get("data_source_id")
            or value.get("primary_source_datasource_id")
            or ds
        )
        schema = value.get("schema_name") or schema
        table = (
            value.get("table_ref")
            or value.get("table_name")
            or value.get("table")
            or value.get("primary_source_table")
            or table
        )
        field = value.get("field_name") or value.get("field") or value.get("column")
        if isinstance(table, str) and table.strip():
            yield (
                int(ds) if str(ds).isdigit() else None,
                str(schema or ""),
                table.strip(),
                field if isinstance(field, str) else "",
            )
        if isinstance(table, str) and table.strip():
            for key in value.get("source_key_fields") or []:
                if isinstance(key, str):
                    yield (
                        int(ds) if str(ds).isdigit() else None,
                        str(schema or ""),
                        table.strip(),
                        key,
                    )
        for k in (
            "fields",
            "source_fields",
            "source_field_refs",
            "identity_rule",
            "primary_source",
            "driving_table",
            "materialization_driver",
        ):
            yield from _refs(value.get(k), ds, schema, table)


def semantic_score(principles, questions):
    # Two independent, actually performed checks; inventory and execution do not enter the denominator.
    parts = {}
    n = principles.get("scored_principles")
    passed = principles.get("passed")
    if (
        principles.get("contract") == "ontology_principles/v2"
        and principles.get("status") in ("pass", "fail")
        and type(n) is int
        and type(passed) is int
        and n > 0
        and 0 <= passed <= n
    ):
        parts["principle_compliance"] = int(100 * passed / n + 0.5)
    counts = Counter(
        s
        for s in questions.values()
        if s in ("answerable", "partially_answerable", "not_answerable", "ambiguous")
    )
    checked = sum(counts.values())
    if checked:
        parts["question_support"] = int(100 * counts["answerable"] / checked + 0.5)
    return {
        "contract": "semantic-health/v1",
        "scores": parts,
        "score": int(sum(parts.values()) / 2 + 0.5) if len(parts) == 2 else None,
        "question_checked": checked,
        "question_answerable": counts["answerable"],
        "question_status_counts": dict(counts),
    }


async def report_facts(db, project_id, ontology_id, *, graph=None):
    if graph is None:
        graph = [
            list(
                (
                    await db.scalars(
                        select(cls)
                        .join(OntologyModel, OntologyModel.id == cls.ontology_id)
                        .where(
                            OntologyModel.project_id == project_id,
                            cls.ontology_id == ontology_id,
                        )
                    )
                ).all()
            )
            for cls in (OntologyEntity, OntologyAttribute, OntologyRelationship)
        ]
    entities, attrs, rels = graph
    keys = set()
    observations = {}
    cache = {}
    readiness = Counter()

    async def observe(obs, kind):
        if not valid_observation(obs, kind) or not await scope_is_current(
            db, project_id, obs["sources"], cache
        ):
            return False
        for source in obs["sources"]:
            keys.update(_refs(source))
        observations[obs["evidence_hash"]] = obs
        return True

    for entity in entities:
        ids = entity.source_datasource_ids or []
        refs = entity.source_refs or []
        keys.update(_refs(refs, ids[0] if len(ids) == 1 else None))
        for ref in refs if isinstance(refs, list) else [refs]:
            rule = ref.get("identity_rule") if isinstance(ref, dict) else None
            val = (
                (rule or {}).get("sample_validation")
                if isinstance(rule, dict)
                else None
            )
            if isinstance(val, dict):
                obs = val.get("sample_evidence")
                if (
                    isinstance(obs, dict)
                    and obs.get("origin") == "controlled_source"
                    and obs.get("subject")
                    == {
                        "rule_hash": digest(
                            {k: v for k, v in rule.items() if k != "sample_validation"}
                        )
                    }
                    and obs.get("outcome")
                    == {
                        "status": val.get("status"),
                        "metrics": val.get("metrics") or {},
                    }
                ):
                    await observe(obs, "identity")
    for attr in attrs:
        keys.update(_refs(attr.source_field_refs))
    for rel in rels:
        keys.update(_refs(rel.source_field_refs))
        keys.update(_refs(rel.relationship_mapping))
        keys.update(_refs(rel.relationship_rule))
        ref = next(
            (
                r
                for r in reversed(rel.evidence_refs or [])
                if isinstance(r, dict)
                and r.get("evidence_type") == "relationship_source_validation"
            ),
            {},
        )
        current = (
            ref.get("contract") == RELATIONSHIP_SOURCE_VALIDATION_CONTRACT
            and relationship_observation_is_bound(ref, rel)
            and await observe(ref.get("sample_evidence"), "relationship")
        )
        intent = (rel.relationship_definition or {}).get(
            "realization"
        ) or rel.materialization_mode
        state = effective_relationship_materialization_status(rel)
        if intent in ("semantic_only", "deferred"):
            state = intent
        elif state == "validated" and not current:
            state = "stale"
        readiness[state] += 1
    mappings = await db.execute(
        select(
            OntologyFieldMapping.datasource_id,
            OntologyFieldMapping.table_name,
            OntologyFieldMapping.field_name,
        )
        .where(
            OntologyFieldMapping.project_id == project_id,
            OntologyFieldMapping.ontology_id == ontology_id,
            OntologyFieldMapping.scope_suppressed.is_(False),
            OntologyFieldMapping.entity_id.is_not(None),
            func.coalesce(OntologyFieldMapping.status, "").notin_(
                ["ignored", "unresolved"]
            ),
        )
        .distinct()
    )
    keys.update((ds, "", name, field or "") for ds, name, field in mappings if name)
    names = {k[2] for k in keys}
    schemas = (
        (
            await db.scalars(
                select(TableSchema)
                .join(DataSource, DataSource.id == TableSchema.data_source_id)
                .where(
                    DataSource.project_id == project_id,
                    or_(
                        TableSchema.table_name.in_(names),
                        TableSchema.table_ref.in_(names),
                    ),
                )
            )
        ).all()
        if names
        else []
    )
    lookup = {}
    for s in schemas:
        for name in {s.table_ref, s.table_name} - {None}:
            lookup.setdefault(name, []).append(s)
    tables = {}
    unresolved = set()
    for ds, schema, name, field in keys:
        matches = [
            s
            for s in lookup.get(name, [])
            if (ds is None or ds == s.data_source_id)
            and (not schema or schema == s.schema_name)
        ]
        if len(matches) != 1:
            unresolved.add((ds, schema, name))
            continue
        s = matches[0]
        item = tables.setdefault(
            s.id,
            {
                "datasource_id": s.data_source_id,
                "schema_name": s.schema_name,
                "table_name": s.table_name,
                "table_ref": s.table_ref,
                "source_row_count": s.row_count,
                "referenced_fields": set(),
            },
        )
        if field:
            item["referenced_fields"].add(field)
    # Confirmed profiles and preview row counts are separately labelled; never fetch raw rows.
    ct = ConfirmedLogicalTable
    preview = cast(ct.preview_data, JSONB)
    arr_len = case(
        (func.jsonb_typeof(preview) == "array", func.jsonb_array_length(preview)),
        else_=None,
    )
    if tables:
        profile_rows = await db.execute(
            select(
                ct.data_source_id,
                ct.name,
                ct.source_object_ref,
                ct.profiling_summary,
                arr_len,
            )
            .where(
                ct.project_id == project_id,
                ct.status == "confirmed",
                ct.data_source_id.in_({v["datasource_id"] for v in tables.values()}),
                ct.name.in_({v["table_name"] for v in tables.values()}),
            )
            .order_by(ct.updated_at, ct.id)
        )
        for ds, name, ref, profile, preview_count in profile_rows:
            schema = (ref or {}).get("schema_name")
            matches = [
                t
                for t in lookup.get(name, [])
                if t.data_source_id == ds and (not schema or t.schema_name == schema)
            ]
            if len(matches) == 1 and matches[0].id in tables:
                tables[matches[0].id].update(
                    profile_recorded=bool(
                        (profile or {}).get("table_profile")
                        or (profile or {}).get("column_profiles")
                    ),
                    cached_preview_rows=preview_count,
                )
    ordered = [
        dict(t, referenced_fields=sorted(t["referenced_fields"]))
        for _, t in sorted(tables.items())
    ]
    # A stored observation may share rows with another check. Display the latest one's count, never sum them.
    last = max(observations.values(), key=lambda o: str(o["observed_at"]), default={})
    knowledge = await db.scalar(
        select(func.count())
        .select_from(OntologyKnowledgeReference)
        .where(
            OntologyKnowledgeReference.project_id == project_id,
            OntologyKnowledgeReference.ontology_id == ontology_id,
        )
    )
    cutoff = latest_rollback(project_id, ontology_id).scalar_subquery()
    question_rows = await db.execute(
        select(
            OntologyQuestionValidation,
            BusinessQuestion.question_id,
            BusinessQuestion.title,
        )
        .join(
            BusinessQuestion,
            BusinessQuestion.id == OntologyQuestionValidation.question_id,
        )
        .where(
            BusinessQuestion.project_id == project_id,
            OntologyQuestionValidation.project_id == project_id,
            OntologyQuestionValidation.ontology_version_id == ontology_id,
            OntologyQuestionValidation.validated_at
            >= func.coalesce(cutoff, OntologyQuestionValidation.validated_at),
        )
        .distinct(OntologyQuestionValidation.question_id)
        .order_by(
            OntologyQuestionValidation.question_id,
            OntologyQuestionValidation.validated_at.desc(),
            OntologyQuestionValidation.id.desc(),
        )
    )
    return (
        {
            "contract": "ontology-source-inventory/v1",
            "scope": "current_ontology_references",
            "tables": ordered,
            "unresolved_table_refs": len(unresolved),
            "schema_count": len(ordered),
            "knowledge_ref_count": knowledge,
            "profile_table_count": sum(
                bool(t.get("profile_recorded")) for t in ordered
            ),
            "cached_preview_rows": sum(
                t["cached_preview_rows"]
                for t in ordered
                if t.get("cached_preview_rows") is not None
            )
            if any(t.get("cached_preview_rows") is not None for t in ordered)
            else None,
            "observation_count": len(observations),
            "latest_sampled_rows": last.get("sampled_rows"),
            "latest_observed_at": last.get("observed_at"),
        },
        dict(readiness),
        question_rows.all(),
    )


async def project_report(db, report, project_id, ontology_id, *, graph=None):
    inventory, execution, questions = await report_facts(
        db, project_id, ontology_id, graph=graph
    )
    assessment = semantic_score(
        report.get("principle_validation") or {},
        {key: row.validation_status for row, key, _ in questions},
    )
    statuses = assessment["question_status_counts"]
    checked = assessment["question_checked"]
    summary = {
        key: statuses.get(key, 0)
        for key in ("answerable", "partially_answerable", "not_answerable", "ambiguous")
    }
    summary.update(
        total=checked,
        average_score=round(
            sum(
                row.answerability_score
                for row, _, _ in questions
                if row.validation_status in statuses
            )
            / checked,
            1,
        )
        if checked
        else None,
    )
    items = [
        dict(
            question_id=key,
            question_title=title,
            **{
                k: getattr(row, k)
                for k in (
                    "validation_id",
                    "validation_status",
                    "answerability_score",
                    "coverage_score",
                    "missing_entities",
                    "missing_relations",
                    "missing_attributes",
                    "ambiguity_notes",
                    "evidence_path",
                    "suggested_repairs",
                )
            },
        )
        for row, key, title in questions
        if row.validation_status in statuses
    ]
    support = build_question_support(summary, items)
    trace = dict(report.get("harness_trace") or {})
    # Project-wide legacy counters are not facts about this model. Do not mutate historical JSON.
    trace.update(
        source_evidence_summary={
            "source_count": inventory["schema_count"],
            "datasource_count": len({t["datasource_id"] for t in inventory["tables"]}),
            "selected_tables": [t["table_name"] for t in inventory["tables"]],
            "sample_row_count": inventory["latest_sampled_rows"],
        },
        source_analysis_summary={
            "profile_table_count": inventory["profile_table_count"],
            "analyzed_table_count": inventory["profile_table_count"],
        },
        knowledge_evidence_summary={
            **(trace.get("knowledge_evidence_summary") or {}),
            "knowledge_item_count": inventory["knowledge_ref_count"],
        },
    )
    return {
        **report,
        "question_support": support,
        "validation_summary": {
            **(report.get("validation_summary") or {}),
            "question_summary": summary,
            "question_coverage": support["coverage_text"],
        },
        "summary": {
            **(report["summary"] if isinstance(report.get("summary"), dict) else {}),
            "relationship_count": sum(execution.values()),
        },
        "harness_trace": trace,
        "source_inventory": inventory,
        "relationship_execution": execution,
        "semantic_assessment": assessment,
        "health_score": assessment["score"],
        "health_label": "评估不足" if assessment["score"] is None else "已评估",
    }
