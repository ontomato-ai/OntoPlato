"""Deterministic Schema drift comparison for source observations."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from app.log_config import get_logger

logger = get_logger(__name__)


class DriftType(str, Enum):
    COLUMN_ADDED = "column_added"
    COLUMN_REMOVED = "column_removed"
    COLUMN_TYPE_CHANGED = "column_type_changed"
    COLUMN_NULLABLE_CHANGED = "column_nullable_changed"
    COLUMN_DEFAULT_CHANGED = "column_default_changed"
    COLUMN_RENAMED = "column_renamed"
    COLUMN_REMOVED_FROM_KEY = "column_removed_from_key"
    TABLE_ADDED = "table_added"
    TABLE_REMOVED = "table_removed"
    TABLE_RENAMED = "table_renamed"
    PK_CHANGED = "pk_changed"
    FK_ADDED = "fk_added"
    FK_REMOVED = "fk_removed"
    INDEX_ADDED = "index_added"
    INDEX_REMOVED = "index_removed"


class Severity(str, Enum):
    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


@dataclass
class SchemaColumn:
    name: str
    data_type: str
    nullable: bool
    is_primary_key: bool = False
    is_foreign_key: bool = False
    default_value: Optional[Any] = None
    comment: str = ""
    physical_id: Optional[str] = None
    length: Optional[int] = None
    precision: Optional[int] = None
    scale: Optional[int] = None


@dataclass
class SchemaTable:
    table_name: str
    comment: str = ""
    columns: List[SchemaColumn] = field(default_factory=list)
    primary_keys: List[str] = field(default_factory=list)
    foreign_keys: List[Dict[str, Any]] = field(default_factory=list)
    indexes: List[Dict[str, Any]] = field(default_factory=list)
    physical_id: Optional[str] = None


@dataclass
class SchemaDrift:
    drift_id: str
    drift_type: DriftType
    table_name: str
    column_name: Optional[str] = None
    description: str = ""
    severity: Severity = Severity.WARNING
    old_value: Optional[Any] = None
    new_value: Optional[Any] = None
    impact_on_import: bool = False
    affected_records: int = 0
    recommendation: str = ""
    compatibility_class: str = "conditional"
    detected_at: datetime = field(default_factory=datetime.now)


@dataclass
class SchemaComparisonResult:
    source: str
    target: str
    compared_at: datetime
    drifts: List[SchemaDrift] = field(default_factory=list)
    tables_added: int = 0
    tables_removed: int = 0
    tables_modified: int = 0
    columns_added: int = 0
    columns_removed: int = 0
    columns_modified: int = 0
    is_compatible: bool = True
    compatibility_issues: List[str] = field(default_factory=list)
    compatibility_class: str = "non_breaking"
    risk_level: str = "low"
    migration_required: bool = False


def _value_token(value: Any) -> str:
    return str(value or "").strip().casefold()


def _index_key(value: Dict[str, Any]) -> str:
    name = _value_token(value.get("name") or value.get("index_name"))
    columns = tuple(_value_token(item) for item in value.get("columns") or value.get("column_names") or [])
    return f"{name}:{columns}"


class SchemaDriftDetector:
    """Compare complete source observations and classify downstream risk."""

    def __init__(self):
        self._schema_cache: Dict[str, SchemaTable] = {}

    def cache_schema(self, source: str, schema: List[SchemaTable]):
        for table in schema:
            self._schema_cache[f"{source}:{table.table_name}"] = table

    def get_cached_schema(self, source: str, table_name: str) -> Optional[SchemaTable]:
        return self._schema_cache.get(f"{source}:{table_name}")

    def compare_schemas(
        self,
        source: str,
        source_schema: List[SchemaTable],
        target_schema: List[SchemaTable],
    ) -> SchemaComparisonResult:
        result = SchemaComparisonResult(source=source, target="baseline", compared_at=datetime.now())
        source_tables = {self._table_key(table): table for table in source_schema}
        target_tables = {self._table_key(table): table for table in target_schema}

        added_keys = set(source_tables) - set(target_tables)
        removed_keys = set(target_tables) - set(source_tables)
        for key in list(added_keys):
            current = source_tables[key]
            match = next(
                (removed for removed in removed_keys if current.physical_id and target_tables[removed].physical_id == current.physical_id),
                None,
            )
            if match is None:
                self._append(
                    result,
                    DriftType.TABLE_ADDED,
                    current.table_name,
                    description=f"表 '{current.table_name}' 在当前 Schema 中新增",
                    severity=Severity.WARNING,
                    compatibility_class="non_breaking",
                    new_value=self._table_value(current),
                    recommendation="生成待纳入建模的资源候选，不自动修改正式本体。",
                )
                result.tables_added += 1
            else:
                removed_keys.remove(match)
                self._append(
                    result,
                    DriftType.TABLE_RENAMED,
                    current.table_name,
                    old_value=target_tables[match].table_name,
                    new_value=current.table_name,
                    description=f"表 '{target_tables[match].table_name}' 重命名为 '{current.table_name}'",
                    severity=Severity.WARNING,
                    compatibility_class="conditional",
                    recommendation="保留旧引用，等待显式 rename 确认后更新映射。",
                )
                result.drifts.extend(self._compare_tables(current, target_tables[match]))
                result.tables_modified += 1
        for key in removed_keys:
            previous = target_tables[key]
            self._append(
                result,
                DriftType.TABLE_REMOVED,
                previous.table_name,
                description=f"表 '{previous.table_name}' 在当前 Schema 中不存在",
                severity=Severity.CRITICAL,
                compatibility_class="breaking",
                old_value=self._table_value(previous),
                impact_on_import=True,
                recommendation="暂停依赖该表的发布并进行人工影响分析。",
            )
            result.tables_removed += 1

        for key in set(source_tables) & set(target_tables):
            current = source_tables[key]
            previous = target_tables[key]
            table_drifts = self._compare_tables(current, previous)
            if table_drifts:
                result.drifts.extend(table_drifts)
                result.tables_modified += 1

        self._update_counts(result)
        result.risk_level = self._calculate_risk_level(result)
        result.compatibility_class = self._calculate_compatibility_class(result)
        result.is_compatible = result.compatibility_class != "breaking"
        result.migration_required = any(
            drift.drift_type in {
                DriftType.TABLE_ADDED,
                DriftType.TABLE_REMOVED,
                DriftType.TABLE_RENAMED,
                DriftType.COLUMN_ADDED,
                DriftType.COLUMN_REMOVED,
                DriftType.COLUMN_RENAMED,
                DriftType.COLUMN_TYPE_CHANGED,
                DriftType.PK_CHANGED,
            }
            for drift in result.drifts
        )
        for index, drift in enumerate(result.drifts, start=1):
            drift.drift_id = f"drift_{index}"
        return result

    @staticmethod
    def _table_key(table: SchemaTable) -> str:
        return _value_token(table.table_name)

    @staticmethod
    def _table_value(table: SchemaTable) -> Dict[str, Any]:
        return {
            "table_name": table.table_name,
            "physical_id": table.physical_id,
            "columns": [column.name for column in table.columns],
        }

    def _compare_tables(self, current: SchemaTable, previous: SchemaTable) -> List[SchemaDrift]:
        drifts: List[SchemaDrift] = []
        current_by_name = {_value_token(column.name): column for column in current.columns}
        previous_by_name = {_value_token(column.name): column for column in previous.columns}
        added = set(current_by_name) - set(previous_by_name)
        removed = set(previous_by_name) - set(current_by_name)
        for key in list(added):
            column = current_by_name[key]
            old_key = next(
                (candidate for candidate in removed if column.physical_id and previous_by_name[candidate].physical_id == column.physical_id),
                None,
            )
            if old_key is not None:
                previous_column = previous_by_name[old_key]
                removed.remove(old_key)
                drifts.append(self._drift(
                    DriftType.COLUMN_RENAMED,
                    current.table_name,
                    current_column=column,
                    old_name=previous_column.name,
                    description=f"列 '{previous_column.name}' 重命名为 '{column.name}'",
                    severity=Severity.WARNING,
                    compatibility_class="conditional",
                    old_value=self._column_value(previous_column),
                    new_value=self._column_value(column),
                    recommendation="等待用户确认 rename 后再更新字段映射。",
                ))
            else:
                drifts.append(self._drift(
                    DriftType.COLUMN_ADDED,
                    current.table_name,
                    current_column=column,
                    description=f"列 '{column.name}' 在当前 Schema 中新增",
                    severity=Severity.WARNING if column.nullable else Severity.CRITICAL,
                    compatibility_class="non_breaking" if column.nullable else "breaking",
                    new_value=self._column_value(column),
                    impact_on_import=not column.nullable,
                    recommendation="生成待映射字段候选，不自动创建正式本体属性。",
                ))
        for key in removed:
            column = previous_by_name[key]
            drifts.append(self._drift(
                DriftType.COLUMN_REMOVED,
                current.table_name,
                current_column=column,
                description=f"列 '{column.name}' 在当前 Schema 中删除",
                severity=Severity.CRITICAL,
                compatibility_class="breaking",
                old_value=self._column_value(column),
                impact_on_import=True,
                recommendation="将来源映射置为 unresolved，并阻断依赖该字段的发布。",
            ))

        # 无稳定列身份的源（MySQL / PolarDB 没有原生列 ID，见 `services/connectors/mysql.py`）
        # 判不出改名：这里只给**候选提示**，不改变语义（仍是"新增 + 删除"）。
        # 为什么不做启发式自动改名：把"删一列 + 加一列"当成 rename，SQL 目标会真的执行
        # RENAME COLUMN，把语义不同的列绑到一起，代价是列内数据错位；而漏判只是多一次人工确认。
        if len(added) == 1 and len(removed) == 1:
            new_column = current_by_name[next(iter(added))]
            old_column = previous_by_name[next(iter(removed))]
            if (
                not new_column.physical_id
                and self._column_type_value(new_column) == self._column_type_value(old_column)
            ):
                added_hint = (
                    f"（疑似由 '{old_column.name}' 改名而来：类型与精度一致；"
                    "该来源没有稳定列身份，未自动按改名处理——确认是改名请走显式改名以保住列内数据，"
                    "否则按新增列处理并补齐映射）"
                )
                removed_hint = f"（疑似改名为 '{new_column.name}'，未自动按改名处理）"
                for drift in drifts:
                    if (
                        drift.drift_type is DriftType.COLUMN_ADDED
                        and str(drift.column_name or "") == new_column.name
                    ):
                        drift.description = f"{drift.description}{added_hint}"
                        drift.recommendation = (
                            "确认是否改名：是则走显式改名（保留列内数据），否则按新增列处理。"
                        )
                    elif (
                        drift.drift_type is DriftType.COLUMN_REMOVED
                        and str(drift.column_name or "") == old_column.name
                    ):
                        drift.description = f"{drift.description}{removed_hint}"

        for key in set(current_by_name) & set(previous_by_name):
            drifts.extend(self._compare_columns(current.table_name, current_by_name[key], previous_by_name[key]))

        current_pk = set(current.primary_keys)
        previous_pk = set(previous.primary_keys)
        if current_pk != previous_pk:
            drifts.append(self._drift(
                DriftType.PK_CHANGED,
                current.table_name,
                description=f"主键从 {sorted(previous_pk)} 变为 {sorted(current_pk)}",
                severity=Severity.CRITICAL,
                compatibility_class="breaking",
                old_value=sorted(previous_pk),
                new_value=sorted(current_pk),
                impact_on_import=True,
                recommendation="暂停同步并重新确认对象身份规则。",
            ))

        current_fks = {_index_key(fk): fk for fk in current.foreign_keys}
        previous_fks = {_index_key(fk): fk for fk in previous.foreign_keys}
        for key in set(current_fks) - set(previous_fks):
            drifts.append(self._drift(
                DriftType.FK_ADDED,
                current.table_name,
                column_name=str(current_fks[key].get("column") or "") or None,
                description="新增外键约束",
                severity=Severity.WARNING,
                compatibility_class="conditional",
                new_value=current_fks[key],
                recommendation="生成关系候选，等待本体关系审查。",
            ))
        for key in set(previous_fks) - set(current_fks):
            drifts.append(self._drift(
                DriftType.FK_REMOVED,
                current.table_name,
                column_name=str(previous_fks[key].get("column") or "") or None,
                description="外键约束被移除",
                severity=Severity.WARNING,
                compatibility_class="conditional",
                old_value=previous_fks[key],
                recommendation="将关联 Relation 标记为待审查。",
            ))

        current_indexes = {_index_key(index): index for index in current.indexes}
        previous_indexes = {_index_key(index): index for index in previous.indexes}
        for key in set(current_indexes) - set(previous_indexes):
            drifts.append(self._drift(
                DriftType.INDEX_ADDED,
                current.table_name,
                description="新增索引",
                severity=Severity.INFO,
                compatibility_class="non_breaking",
                new_value=current_indexes[key],
                recommendation="记录 Schema 变化；通常不需要修改本体映射。",
            ))
        for key in set(previous_indexes) - set(current_indexes):
            drifts.append(self._drift(
                DriftType.INDEX_REMOVED,
                current.table_name,
                description="索引被移除",
                severity=Severity.INFO,
                compatibility_class="conditional",
                old_value=previous_indexes[key],
                recommendation="检查增量读取和查询性能，不自动改变发布规则。",
            ))
        return drifts

    @staticmethod
    def _rendered_type(column: SchemaColumn) -> str:
        """把列类型渲染成带长度/精度的完整写法（如 ``numeric(12,2)``）。

        类型身份（``_column_type_value``）包含 length/precision/scale，所以
        ``numeric(12,2) → numeric(14,2)`` 会被判成类型变更；若描述只打印基础类型，
        就会渲染成"类型从 'numeric' 变为 'numeric'"，用户无法判断到底改了什么。
        """
        base = str(column.data_type or "unknown")
        if column.length:
            return f"{base}({int(column.length)})"
        if column.precision:
            if column.scale:
                return f"{base}({int(column.precision)},{int(column.scale)})"
            return f"{base}({int(column.precision)})"
        return base

    def _compare_columns(self, table_name: str, current: SchemaColumn, previous: SchemaColumn) -> List[SchemaDrift]:
        drifts: List[SchemaDrift] = []
        if self._column_type_value(current) != self._column_type_value(previous):
            severity, compatibility = self._type_change(current.data_type, previous.data_type)
            drifts.append(self._drift(
                DriftType.COLUMN_TYPE_CHANGED,
                table_name,
                current_column=current,
                description=(
                    f"列 '{current.name}' 类型从 "
                    f"'{self._rendered_type(previous)}' 变为 '{self._rendered_type(current)}'"
                ),
                severity=severity,
                compatibility_class=compatibility,
                old_value=self._column_value(previous),
                new_value=self._column_value(current),
                recommendation="重新验证可执行映射规则的类型转换和目标字段契约。",
            ))
        if current.nullable != previous.nullable:
            drifts.append(self._drift(
                DriftType.COLUMN_NULLABLE_CHANGED,
                table_name,
                current_column=current,
                description=f"列 '{current.name}' nullable 从 '{previous.nullable}' 变为 '{current.nullable}'",
                severity=Severity.INFO if current.nullable else Severity.WARNING,
                compatibility_class="non_breaking" if current.nullable else "conditional",
                old_value=previous.nullable,
                new_value=current.nullable,
                recommendation="放宽约束可进入候选；收紧约束必须先运行数据质量校验。",
            ))
        if current.default_value != previous.default_value:
            drifts.append(self._drift(
                DriftType.COLUMN_DEFAULT_CHANGED,
                table_name,
                current_column=current,
                description=f"列 '{current.name}' 默认值发生变化",
                severity=Severity.INFO,
                compatibility_class="conditional",
                old_value=previous.default_value,
                new_value=current.default_value,
                recommendation="只影响后续新增数据，是否回填必须人工确认。",
            ))
        return drifts

    @staticmethod
    def _column_type_value(column: SchemaColumn) -> tuple[Any, ...]:
        return (column.data_type.casefold(), column.length, column.precision, column.scale)

    @staticmethod
    def _column_value(column: SchemaColumn) -> Dict[str, Any]:
        return {
            "name": column.name,
            "physical_id": column.physical_id,
            "data_type": column.data_type,
            "nullable": column.nullable,
            "default": column.default_value,
            "length": column.length,
            "precision": column.precision,
            "scale": column.scale,
        }

    @staticmethod
    def _type_change(new_type: str, old_type: str) -> tuple[Severity, str]:
        old = old_type.casefold().split("(")[0].strip()
        new = new_type.casefold().split("(")[0].strip()
        if (old, new) in {
            ("int", "bigint"),
            ("integer", "bigint"),
            ("varchar", "text"),
            ("smallint", "int"),
            ("float", "double"),
        }:
            return Severity.INFO, "non_breaking"
        if (old, new) in {
            ("varchar", "int"),
            ("int", "varchar"),
            ("date", "datetime"),
            ("datetime", "date"),
        }:
            return Severity.CRITICAL, "breaking"
        return Severity.WARNING, "conditional"

    @staticmethod
    def _drift(
        drift_type: DriftType,
        table_name: str,
        *,
        current_column: Optional[SchemaColumn] = None,
        old_name: Optional[str] = None,
        column_name: Optional[str] = None,
        description: str,
        severity: Severity,
        compatibility_class: str,
        old_value: Optional[Any] = None,
        new_value: Optional[Any] = None,
        impact_on_import: bool = False,
        recommendation: str = "",
    ) -> SchemaDrift:
        return SchemaDrift(
            drift_id="",
            drift_type=drift_type,
            table_name=table_name,
            column_name=column_name or (current_column.name if current_column else old_name),
            description=description,
            severity=severity,
            old_value=old_value,
            new_value=new_value,
            impact_on_import=impact_on_import,
            compatibility_class=compatibility_class,
            recommendation=recommendation,
        )

    def _append(self, result: SchemaComparisonResult, drift_type: DriftType, table_name: str, **kwargs: Any) -> None:
        result.drifts.append(self._drift(drift_type, table_name, **kwargs))

    @staticmethod
    def _update_counts(result: SchemaComparisonResult) -> None:
        result.columns_added = sum(item.drift_type == DriftType.COLUMN_ADDED for item in result.drifts)
        result.columns_removed = sum(item.drift_type == DriftType.COLUMN_REMOVED for item in result.drifts)
        result.columns_modified = sum(item.drift_type in {
            DriftType.COLUMN_TYPE_CHANGED,
            DriftType.COLUMN_NULLABLE_CHANGED,
            DriftType.COLUMN_DEFAULT_CHANGED,
            DriftType.COLUMN_RENAMED,
        } for item in result.drifts)

    @staticmethod
    def _calculate_risk_level(result: SchemaComparisonResult) -> str:
        critical = sum(item.severity == Severity.CRITICAL for item in result.drifts)
        warnings = sum(item.severity == Severity.WARNING for item in result.drifts)
        if critical:
            return "critical"
        if warnings > 3:
            return "high"
        if warnings:
            return "medium"
        return "low"

    @staticmethod
    def _calculate_compatibility_class(result: SchemaComparisonResult) -> str:
        classes = {item.compatibility_class for item in result.drifts}
        if "breaking" in classes:
            return "breaking"
        if "conditional" in classes:
            return "conditional"
        return "non_breaking"

    def generate_migration_script(self, source_schema: List[SchemaTable], target_schema: List[SchemaTable]) -> Dict[str, Any]:
        comparison = self.compare_schemas("source", source_schema, target_schema)
        statements: List[str] = []
        for drift in comparison.drifts:
            if drift.drift_type == DriftType.TABLE_ADDED:
                table = next((table for table in source_schema if table.table_name == drift.table_name), None)
                if table:
                    statements.append(self._generate_create_table_sql(table))
            elif drift.drift_type == DriftType.COLUMN_ADDED:
                statements.append(f"ALTER TABLE {drift.table_name} ADD COLUMN {drift.column_name} {drift.new_value};")
            elif drift.drift_type == DriftType.COLUMN_TYPE_CHANGED:
                statements.append(f"ALTER TABLE {drift.table_name} ALTER COLUMN {drift.column_name} TYPE {drift.new_value};")
        return {"statements": statements, "risk_level": comparison.risk_level, "warnings": comparison.compatibility_issues}

    @staticmethod
    def _generate_create_table_sql(table: SchemaTable) -> str:
        columns_sql = []
        for column in table.columns:
            definition = f"{column.name} {column.data_type}"
            if not column.nullable:
                definition += " NOT NULL"
            if column.default_value is not None:
                definition += f" DEFAULT {column.default_value}"
            columns_sql.append(definition)
        if table.primary_keys:
            columns_sql.append(f"PRIMARY KEY ({', '.join(table.primary_keys)})")
        column_sql = ",\n  ".join(columns_sql)
        return f"CREATE TABLE {table.table_name} (\n  {column_sql}\n);"


schema_drift_detector = SchemaDriftDetector()


__all__ = [
    "DriftType",
    "Severity",
    "SchemaColumn",
    "SchemaTable",
    "SchemaDrift",
    "SchemaComparisonResult",
    "SchemaDriftDetector",
    "schema_drift_detector",
]
