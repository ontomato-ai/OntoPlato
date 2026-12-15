"""把画布中间表的受控投影物化为项目内数据集。"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
import hashlib
import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource, DatasourceRow, Project, TableSchema
from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES, ONLINE_STRUCTURED_SOURCE_TYPES
from services.source_change_lock import acquire_source_change_lock
from services.sql_dataset_service import (
    DATASET_SOURCE_KIND, SqlDatasetError, _dataset_host, _persist_dataset_rows,
    dataset_table_name, json_safe_row,
)
from services.typed_values import decode_persisted_row, encode_typed

MAX_ROWS = 20_000
MAX_BYTES = 16 * 1024 * 1024
MAX_CELLS = 1_000_000
MAX_SOURCES = 8
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
SourceIndex = Annotated[int, Field(ge=0, lt=MAX_SOURCES, strict=True)]
Scalar = str | int | float | bool


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class FileTable(Contract):
    datasource_id: int = Field(gt=0, strict=True)
    table_name: Name


class LiteralRule(Contract):
    mode: Literal["fixed_value", "default_value"]
    value: Scalar


class RuleStep(Contract):
    type: Name
    params: dict = Field(default_factory=dict)


class RowRule(Contract):
    target_type: Name
    steps: list[RuleStep] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def validate_steps(self):
        from services.mapping_operator_contract import normalize_operator_params

        row_operators = {
            "direct", "fixed_value", "default_value", "clean", "trim", "null_normalize",
            "type_cast", "cast", "concat", "merge", "coalesce", "split", "regex_extract",
            "json_extract", "date_format", "date_diff", "classify", "enum_map", "lookup_map",
            "expression", "compute",
        }
        for step in self.steps:
            if step.type not in row_operators:
                raise ValueError(f"组合规则暂不支持原地执行 {step.type}，请先生成中间结果")
            step.params = normalize_operator_params(step.type, step.params)

        return self


class Input(Contract):
    field: Name
    rule: LiteralRule | RowRule | None = None


class UnionColumn(Contract):
    name: Name
    inputs: list[Input | None] = Field(min_length=2, max_length=MAX_SOURCES)


class JoinColumn(Input):
    name: Name
    source: SourceIndex


class JoinCondition(Contract):
    left_field: Name
    right_field: Name
    left_rule: RowRule | None = None
    right_rule: RowRule | None = None

    @model_validator(mode="after")
    def validate_comparison(self):
        from services.relationship_key_projection import comparison_domain

        domains = [comparison_domain(rule.target_type) for rule in (self.left_rule, self.right_rule) if rule]
        if None in domains or len(set(domains)) > 1:
            raise ValueError("连接两侧必须使用相同的比较类型")
        return self


class JoinStep(JoinCondition):
    type: Literal["left", "inner", "right"]
    left_source: SourceIndex
    additional_conditions: list[JoinCondition] = Field(default_factory=list, max_length=15)


class AggregateColumn(Contract):
    name: Name
    operation: Literal["count", "sum", "min", "max", "avg"]
    field: Name | None = None


class Grouping(Contract):
    fields: list[Name] = Field(min_length=1, max_length=32)
    measures: list[AggregateColumn] = Field(min_length=1, max_length=32)


class Composition(Contract):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    key_fields: list[Name] = Field(min_length=1, max_length=32)
    sources: list[FileTable] = Field(min_length=2, max_length=MAX_SOURCES)
    grouping: Grouping | None = None


class RowUnion(Composition):
    kind: Literal["union"]
    columns: list[UnionColumn] = Field(min_length=1, max_length=128)


class TableJoin(Composition):
    kind: Literal["join"]
    columns: list[JoinColumn] = Field(min_length=1, max_length=128)
    joins: list[JoinStep] = Field(min_length=1, max_length=MAX_SOURCES - 1)


CanvasComposition = Annotated[RowUnion | TableJoin, Field(discriminator="kind")]
CanvasCompositionRequest = TypeAdapter(CanvasComposition)


def _checks(request, schemas):
    fields = []
    for schema in schemas:
        columns = schema.columns or []
        if isinstance(columns, dict):
            columns = columns.get("columns") or columns.get("fields") or []
        fields.append({str(column.get("name") or column.get("field_name") or "")
                       for column in columns if isinstance(column, dict)})

    refs = []

    def require_field(index, field, rule=None):
        from services.relationship_key_projection import projection_fields

        required = projection_fields(field, [step.model_dump() for step in rule.steps]) if isinstance(rule, RowRule) else [field]
        for name in required:
            if name not in fields[index]:
                raise SqlDatasetError(f"来源表「{schemas[index].table_name}」没有字段「{name}」")
            refs.append({"datasource_id": request.sources[index].datasource_id,
                         "table_name": schemas[index].table_name, "field_name": name})

    if isinstance(request, RowUnion):
        for column in request.columns:
            if len(column.inputs) != len(fields):
                raise SqlDatasetError("每个合并列必须按来源表顺序声明输入")
            for index, item in enumerate(column.inputs):
                if item:
                    require_field(index, item.field, item.rule)
    else:
        if len(request.joins) != len(fields) - 1:
            raise SqlDatasetError("请为每张加入的表设置连接条件")
        for right, step in enumerate(request.joins, 1):
            if step.left_source >= right:
                raise SqlDatasetError("连接左侧必须是此前已加入的来源表")
            for condition in (step, *step.additional_conditions):
                require_field(step.left_source, condition.left_field, condition.left_rule)
                require_field(right, condition.right_field, condition.right_rule)
        for column in request.columns:
            if column.source >= len(fields):
                raise SqlDatasetError("连接列引用了不存在的来源表")
            require_field(column.source, column.field, column.rule)
    return refs


def _value(row, item, lookup_resolver=None):
    if row is None or item is None:
        return None
    return _evaluate_rule(row, item.field, item.rule, lookup_resolver)


def _evaluate_rule(row, field, rule, lookup_resolver=None):
    value = row.get(field)
    if isinstance(rule, RowRule):
        from app.services.mapping_value_executor import apply_mapping_transform

        return apply_mapping_transform(value, {
            "target": {"target_type_final": rule.target_type},
            "_mapping_ir": {"execution_plan": [step.model_dump() for step in rule.steps]},
        }, row, lookup_resolver=lookup_resolver)
    if rule is not None and (
        rule.mode == "fixed_value" or value is None or isinstance(value, str) and not value.strip()
    ):
        return rule.value
    return value


def _join_key(value):
    if isinstance(value, (list, dict, set, tuple)):
        raise SqlDatasetError("关联字段必须是标量，不能使用数组或对象")
    kind = "number" if type(value) in (int, float, Decimal) else type(value)
    return kind, value


def _comparison_join_key(row, field, rule, target_type, lookup_resolver=None):
    if row is None:
        return None
    if target_type is None:
        value = row.get(field)
        return _join_key(value) if value is not None else None
    from services.relationship_key_projection import project_join_key

    return project_join_key(row, field, {
        "target_type": target_type,
        "execution_plan": [step.model_dump() for step in rule.steps] if rule else [],
    }, lookup_resolver=lookup_resolver)


def _emit_rows(request, inputs, join_stats=None, lookup_resolver=None, join_samples=None):
    if isinstance(request, RowUnion):
        for branch, rows in enumerate(inputs):
            for row in rows:
                yield {column.name: _value(row, column.inputs[branch], lookup_resolver) for column in request.columns}
        return

    joined = [(row,) for row in inputs[0]]
    for right_index, (right_rows, step) in enumerate(zip(inputs[1:], request.joins), start=1):
        lookup = defaultdict(list)
        conditions = (step, *step.additional_conditions)

        def comparison_key(row, side):
            values = []
            for condition in conditions:
                rule = getattr(condition, f"{side}_rule")
                comparison_rule = rule or condition.left_rule or condition.right_rule
                value = _comparison_join_key(
                    row, getattr(condition, f"{side}_field"), rule,
                    comparison_rule.target_type if comparison_rule else None,
                    lookup_resolver,
                )
                if value is None:
                    return None
                values.append(value)
            return tuple(values)

        for index, row in enumerate(right_rows):
            key = comparison_key(row, "right")
            if key is not None:
                lookup[key].append((index, row))
        next_rows = []
        matched_right = set()
        matched_left = multi_match_left = matched_pairs = 0
        samples = []
        sample_categories = defaultdict(int)
        for partial in joined:
            left = partial[step.left_source]
            key = comparison_key(left, "left")
            matches = lookup.get(key, ()) if key is not None else ()
            if matches:
                matched_left += 1
                matched_pairs += len(matches)
                multi_match_left += len(matches) > 1
                matched_right.update(index for index, _ in matches)
            if join_samples is not None:
                category = 'multiple' if len(matches) > 1 else 'matched' if matches else 'unmatched_left'
                if sample_categories[category] < 3:
                    sample_categories[category] += 1
                    right = matches[0][1] if matches else None
                    samples.append({
                        'status': category,
                        'left_raw': [left.get(item.left_field) if left is not None else None for item in conditions],
                        'right_raw': [right.get(item.right_field) if right is not None else None for item in conditions],
                        'left_key': key,
                        'right_key': comparison_key(right, 'right') if right is not None else None,
                    })
            if not matches and step.type == "left":
                matches = ((None, None),)
            if len(next_rows) + len(matches) > MAX_ROWS:
                raise SqlDatasetError(f"连接结果超过 {MAX_ROWS} 行上限，未生成数据集")
            next_rows.extend((*partial, match) for _, match in matches)
        if join_stats is not None:
            join_stats.append({
                "matched_pairs": matched_pairs, "unmatched_left": len(joined) - matched_left,
                "unmatched_right": len(right_rows) - len(matched_right), "multi_match_left": multi_match_left,
            })
        if join_samples is not None:
            for index, right in enumerate(right_rows):
                if index in matched_right:
                    continue
                samples.append({
                    'status': 'unmatched_right', 'left_raw': None,
                    'right_raw': [right.get(item.right_field) for item in conditions],
                    'left_key': None, 'right_key': comparison_key(right, 'right'),
                })
                sample_categories['unmatched_right'] += 1
                if sample_categories['unmatched_right'] == 3:
                    break
            join_samples.append(samples)
        if step.type == "right":
            if len(next_rows) + len(right_rows) - len(matched_right) > MAX_ROWS:
                raise SqlDatasetError(f"连接结果超过 {MAX_ROWS} 行上限，未生成数据集")
            empty_left = (None,) * right_index
            next_rows.extend((*empty_left, row) for index, row in enumerate(right_rows) if index not in matched_right)
        joined = next_rows
    for partial in joined:
        yield {column.name: _value(partial[column.source], column, lookup_resolver) for column in request.columns}


def _composition_operands(request):
    operands = []
    if isinstance(request, RowUnion):
        operands.extend((index, item.field, item.rule) for column in request.columns
                        for index, item in enumerate(column.inputs) if item is not None)
    else:
        operands.extend((column.source, column.field, column.rule) for column in request.columns)
        for index, step in enumerate(request.joins, 1):
            for condition in (step, *step.additional_conditions):
                operands.extend(((step.left_source, condition.left_field, condition.left_rule),
                                 (index, condition.right_field, condition.right_rule)))
    return operands


async def _prepare_lookups(db, project_id, operands, inputs):
    from services.mapping_lookup import MappingLookupBatch, _LookupPending, table_lookup_source
    from services.ontology_modeling_source_evidence import OntologyModelingScopeGuard
    from services.sample_evidence import digest

    lookup_operands = []
    refs = []
    for index, field, rule in operands:
        if not isinstance(rule, RowRule):
            continue
        sources = [table_lookup_source(step.params) for step in rule.steps if step.type == 'lookup_map']
        sources = [source for source in sources if source is not None]
        if sources:
            lookup_operands.append((index, field, rule))
        for source in sources:
            refs.extend({'datasource_id': source.datasource_id, 'table_name': source.table_ref or source.table,
                         'field_name': name} for name in (*source.match_fields, source.return_field))
    if not lookup_operands:
        return None, None
    await OntologyModelingScopeGuard(db).validate_refs(project_id=project_id, refs=refs, read_only=True)
    batch = MappingLookupBatch(db, project_id, use_current_transaction=True)
    results = []

    def resolve(value, params):
        result = batch.resolve(value, params)
        results.append(result)
        return result

    for _ in range(max(len(rule.steps) for _, _, rule in lookup_operands) + 1):
        results.clear()
        for index, field, rule in lookup_operands:
            for row in inputs[index]:
                try:
                    _evaluate_rule(row, field, rule, resolve)
                except _LookupPending:
                    continue
        if not batch.pending:
            return batch.resolve, digest(results)
        await batch.load_pending()
    raise SqlDatasetError('查表规则未能完成计算')


def _group_rows(rows, grouping):
    groups = {}
    for row in rows:
        raw_key = tuple(row[field] for field in grouping.fields)
        key = tuple(_join_key(value) for value in raw_key)
        _, metrics = groups.setdefault(key, (raw_key, [None] * len(grouping.measures)))
        for index, measure in enumerate(grouping.measures):
            value = row[measure.field] if measure.field else None
            previous = metrics[index]
            if measure.operation == "count":
                metrics[index] = (previous or 0) + int(measure.field is None or value is not None)
                continue
            if value is None:
                continue
            if type(value) not in (int, float, Decimal):
                raise SqlDatasetError(f"聚合列「{measure.field}」需要数字或空值")
            number = Decimal(str(value))
            if not number.is_finite():
                raise SqlDatasetError(f"聚合列「{measure.field}」含非有限数字")
            if measure.operation == "min":
                metrics[index] = number if previous is None else min(number, previous)
            elif measure.operation == "max":
                metrics[index] = number if previous is None else max(number, previous)
            else:
                total, count = previous or (Decimal(0), 0)
                metrics[index] = total + number, count + 1
    for raw_key, metrics in groups.values():
        row = dict(zip(grouping.fields, raw_key))
        for measure, result in zip(grouping.measures, metrics):
            if result is not None and measure.operation in {"sum", "avg"}:
                total, count = result
                result = total if measure.operation == "sum" else total / count
            row[measure.name] = result
        yield row


async def materialize_canvas_composition(
    db: AsyncSession, *, project_id: int, request: CanvasComposition, actor_id: int | None = None,
    preview: bool = False, expected_result: str | None = None,
) -> dict:
    """读取项目登记的结构化来源。超预算或文件行不完整时不写入。"""
    projected_names = [column.name for column in request.columns]
    names = projected_names
    grouping = request.grouping
    preserve_types = grouping is not None or any(
        isinstance(item.rule, RowRule)
        for column in request.columns
        for item in (column.inputs if isinstance(request, RowUnion) else [column])
        if item is not None
    )
    if grouping:
        if len(set(grouping.fields)) != len(grouping.fields) or not set(grouping.fields) <= set(projected_names):
            raise SqlDatasetError("分组键必须来自中间表的不同输出列")
        if set(request.key_fields) != set(grouping.fields):
            raise SqlDatasetError("聚合结果必须使用全部分组字段作为稳定键")
        for measure in grouping.measures:
            if (measure.field and measure.field not in projected_names) or (not measure.field and measure.operation != "count"):
                raise SqlDatasetError(f"聚合「{measure.name}」的输入列无效")
        names = [*grouping.fields, *(measure.name for measure in grouping.measures)]
    checked_names = [projected_names, names]
    if any(len({name.casefold() for name in columns}) != len(columns) for columns in checked_names) or any(
        name.casefold().lstrip("_").startswith("datagov_") or name.casefold() == "source_row_id"
        for columns in checked_names for name in columns
    ):
        raise SqlDatasetError("输出列名不能重复或使用平台保留名称")
    if len(set(request.key_fields)) != len(request.key_fields) or not set(request.key_fields) <= set(names):
        raise SqlDatasetError("稳定键必须由不重复的输出列组成")
    source_keys = [(item.datasource_id, item.table_name) for item in request.sources]
    if len(set(source_keys)) != len(source_keys):
        raise SqlDatasetError("来源表不能重复")

    # 同一项目的画布物化串行，避免并发创建重复托管源或同名快照。
    await db.execute(select(Project.id).where(Project.id == project_id).with_for_update())
    source_ids = sorted({item.datasource_id for item in request.sources})
    sources = {source.id: source for source in (await db.scalars(select(DataSource).where(
        DataSource.project_id == project_id, DataSource.id.in_(source_ids),
    ))).all()}
    if len(sources) != len(source_ids):
        raise SqlDatasetError("来源数据源不存在或不属于当前项目")
    if any(source.type not in LOCAL_STRUCTURED_SOURCE_TYPES | ONLINE_STRUCTURED_SOURCE_TYPES for source in sources.values()):
        raise SqlDatasetError("来源必须是已登记的结构化数据源")
    for source_id in source_ids:
        await acquire_source_change_lock(db, source_id)

    schemas = []
    for datasource_id, table_name in source_keys:
        matches = (await db.scalars(select(TableSchema).where(
            TableSchema.data_source_id == datasource_id, TableSchema.table_name == table_name,
        ).limit(2))).all()
        if len(matches) != 1 or (sources[datasource_id].type in LOCAL_STRUCTURED_SOURCE_TYPES
                                 and (matches[0].row_count is None or matches[0].row_count < 0)):
            raise SqlDatasetError(f"来源表「{table_name}」没有唯一且完整的已持久化表结构")
        schemas.append(matches[0])
    if sum(schema.row_count for schema in schemas if sources[schema.data_source_id].type in LOCAL_STRUCTURED_SOURCE_TYPES) > MAX_ROWS:
        raise SqlDatasetError(f"各来源表合计超过 {MAX_ROWS} 行上限")
    from services.ontology_modeling_source_evidence import OntologyModelingScopeGuard

    refs = _checks(request, schemas)
    await OntologyModelingScopeGuard(db).validate_refs(project_id=project_id, refs=refs, read_only=True)

    inputs = []
    input_bytes = 0
    source_hasher = hashlib.sha256()
    from contextlib import aclosing
    from services.derived_instance_dataset import _source_rows

    from services.source_row_scope import resolve_row_scope_from_config, row_is_kept

    for schema in schemas:
        rows = []
        source = sources[schema.data_source_id]
        selected_fields = {
            ref['field_name'] for ref in refs
            if ref['datasource_id'] == schema.data_source_id and ref['table_name'] == schema.table_name
        }
        prior_count = sum(map(len, inputs))
        if source.type in ONLINE_STRUCTURED_SOURCE_TYPES:
            async with aclosing(_source_rows(db, project_id, source, schema.table_name)) as stream:
                async for row in stream:
                    if prior_count + len(rows) >= MAX_ROWS:
                        raise SqlDatasetError(f"各来源表合计超过 {MAX_ROWS} 行上限")
                    row = {field: row.get(field) for field in selected_fields}
                    input_bytes += len(json.dumps(encode_typed(row), ensure_ascii=False).encode("utf-8"))
                    if input_bytes > MAX_BYTES:
                        raise SqlDatasetError("来源数据超过 16 MiB 上限，未生成数据集")
                    rows.append(row)
            inputs.append(rows)
            continue
        stream = await db.stream(select(DatasourceRow.row_data, DatasourceRow.source_row_ref).where(
            DatasourceRow.datasource_id == schema.data_source_id,
            DatasourceRow.table_name == schema.table_name,
            DatasourceRow.row_state == "active",
        ).order_by(DatasourceRow.row_index, DatasourceRow.id).limit(schema.row_count + 1)
          .execution_options(yield_per=128))
        source_count = 0
        row_scope = resolve_row_scope_from_config(source.config) or {}
        try:
            async for row_data, source_ref in stream:
                source_count += 1
                row = decode_persisted_row(row_data, source_ref)
                if not row_is_kept(row, row_scope.get('exclusions', []), match_mode=row_scope.get('match_mode', 'any')):
                    continue
                if prior_count + len(rows) >= MAX_ROWS:
                    raise SqlDatasetError(f"各来源表合计超过 {MAX_ROWS} 行上限")
                row = {field: row.get(field) for field in selected_fields}
                input_bytes += len(json.dumps(encode_typed(row), ensure_ascii=False).encode("utf-8"))
                if input_bytes > MAX_BYTES:
                    raise SqlDatasetError("来源数据超过 16 MiB 上限，未生成数据集")
                rows.append(row)
        finally:
            await stream.close()
        if source_count != schema.row_count:
            raise SqlDatasetError(f"来源表「{schema.table_name}」的持久行不完整或与登记行数不一致")
        inputs.append(rows)

    output, seen_keys = [], set()
    output_bytes = 0
    hasher = hashlib.sha256()
    join_stats = []
    join_samples = []
    resolver, lookup_fingerprint = await _prepare_lookups(db, project_id, _composition_operands(request), inputs)
    projected_rows = _emit_rows(request, inputs, join_stats=join_stats if preview else None,
                                lookup_resolver=resolver, join_samples=join_samples if preview else None)
    if grouping:
        projected_rows = _group_rows(projected_rows, grouping)
    for row in projected_rows:
        if not preserve_types:
            row = json_safe_row(row)
        if (len(output) + 1) * len(names) > MAX_CELLS:
            raise SqlDatasetError("结果超过 100 万单元格上限，未生成数据集")
        key = tuple(row[field] for field in request.key_fields)
        if any(value is None or isinstance(value, str) and not value.strip()
               or not isinstance(value, (str, int, float, bool, Decimal)) for value in key):
            raise SqlDatasetError(f"结果第 {len(output) + 1} 行的稳定键缺失、为空或不是标量")
        # 使用共享持久化校验的规范化方式，排除退化为物理行号和重复键。
        normalized_key = tuple(str(value).strip() for value in key)
        if normalized_key in seen_keys:
            raise SqlDatasetError("结果存在重复稳定键，请增加能区分每行的输出列")
        seen_keys.add(normalized_key)
        payload = encode_typed(row) if preserve_types else row
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")
        output_bytes += len(raw)
        if output_bytes > MAX_BYTES:
            raise SqlDatasetError("结果数据超过 16 MiB 上限，未生成数据集")
        hasher.update(raw + b"\n")
        output.append(row)

    counts = [len(rows) for rows in inputs]
    for rows in inputs:
        source_hasher.update(b"branch\n")
        for row in rows:
            source_hasher.update(json.dumps(encode_typed(row), ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8") + b"\n")
    fingerprint = hashlib.sha256(
        json.dumps([project_id, request.model_dump(mode="json"), counts, source_hasher.hexdigest(), lookup_fingerprint, hasher.hexdigest()],
                   ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    if preview:
        return {"kind": request.kind, "row_count": len(output), "input_row_counts": counts,
                "columns": names, "sample": [json_safe_row(row) for row in output[:10]],
                "join_stats": join_stats, "join_samples": json_safe_row({"samples": join_samples})["samples"],
                "result_fingerprint": fingerprint}
    if expected_result is not None and expected_result != fingerprint:
        raise SqlDatasetError("组合数据或规则已变化，请重新预览")

    # 独立的表名空间避免同名 SQL 数据集的刷新覆盖画布快照。
    table_name = "cv_" + dataset_table_name(request.name).removeprefix("ds_")
    host = await _dataset_host(db, project_id=project_id)
    exists = await db.scalar(select(TableSchema.id).where(
        TableSchema.data_source_id == host.id, TableSchema.table_name == table_name,
    ).limit(1))
    if exists is not None:
        raise SqlDatasetError("同名画布数据集已存在，请修改数据集名称")
    result = await _persist_dataset_rows(
        db, project_id=project_id, host=host, table_name=table_name, name=request.name,
        rows=output, key_fields=request.key_fields, output_columns=names, preserve_types=preserve_types,
        dataset_meta={"source_object_kind": DATASET_SOURCE_KIND, "dataset": {
            "name": request.name, "key_fields": request.key_fields,
            "composition": request.model_dump(mode="json"), "input_row_counts": counts,
        }}, content_source=f"canvas-composition:{hasher.hexdigest()}", actor_id=actor_id,
    )
    return {**result, "kind": request.kind, "input_row_counts": counts}
