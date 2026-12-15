"""数据质量评估服务 — 面向本体建模就绪度

评估维度（4 个）：
1. 实体可识别性 — 表是否有可靠的主键/标识符字段
2. 关系可推断性 — 表间是否存在可推断的关联关系（外键、共名字段等）
3. 字段语义清晰度 — 字段名/注释是否能推断出业务含义
4. 建模数据完备性 — 关键字段的空值率是否影响建模
"""
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field
from enum import Enum
from datetime import datetime
from collections import Counter
import re

from app.log_config import get_logger

logger = get_logger(__name__)


class QualityDimension(str, Enum):
    """本体建模就绪度维度"""
    IDENTIFIABILITY = "identifiability"        # 实体可识别性
    RELATIONSHIP = "relationship"              # 关系可推断性
    SEMANTIC_CLARITY = "semantic_clarity"       # 字段语义清晰度
    COMPLETENESS = "completeness"              # 建模数据完备性


class QualityLevel(str, Enum):
    EXCELLENT = "excellent"   # >= 95
    GOOD = "good"            # >= 85
    ACCEPTABLE = "acceptable" # >= 70
    POOR = "poor"           # >= 50
    CRITICAL = "critical"    # < 50
    UNKNOWN = "unknown"


@dataclass
class QualityIssue:
    issue_id: str
    dimension: QualityDimension
    table_name: str
    column_name: str

    issue_type: str
    description: str
    severity: str  # critical, high, medium, low

    affected_count: int
    affected_percentage: float

    sample_values: List[Any] = field(default_factory=list)
    recommendation: str = ""
    detail: Dict[str, Any] = field(default_factory=dict)
    detected_at: datetime = field(default_factory=datetime.now)


@dataclass
class FieldQuality:
    column_name: str = None
    table_name: str = None

    identifiability: float = 0.0
    semantic_clarity: float = 0.0
    completeness: float = 0.0

    overall_score: float = 0.0
    issues: List[QualityIssue] = field(default_factory=list)

    total_count: int = 0
    null_count: int = 0
    unique_count: int = 0
    invalid_count: int = 0

    is_identifier: bool = False
    is_enum: bool = False
    is_foreign_key: bool = False
    inferred_type: str = ""  # identifier, foreign_key, enum, attribute, timestamp


@dataclass
class TableQuality:
    table_name: str = None

    identifiability: float = 0.0
    relationship: float = 0.0
    semantic_clarity: float = 0.0
    completeness: float = 0.0

    overall_score: float = 0.0
    quality_level: QualityLevel = QualityLevel.UNKNOWN

    fields: List[FieldQuality] = field(default_factory=list)
    issues: List[QualityIssue] = field(default_factory=list)

    row_count: int = 0
    column_count: int = 0
    analyzed_at: datetime = field(default_factory=datetime.now)

    has_identifier: bool = False
    identifier_fields: List[str] = field(default_factory=list)
    potential_fk_fields: List[str] = field(default_factory=list)
    enum_fields: List[str] = field(default_factory=list)


@dataclass
class QualityReport:
    report_id: str
    project_id: str

    overall_score: float
    quality_level: QualityLevel

    dimension_scores: Dict[str, float] = field(default_factory=dict)
    tables: List[TableQuality] = field(default_factory=list)
    all_issues: List[QualityIssue] = field(default_factory=list)
    summary: Dict[str, Any] = field(default_factory=dict)

    started_at: datetime = None
    completed_at: datetime = None
    duration_seconds: float = 0.0


# ────────────────────── 辅助函数 ──────────────────────

_ID_SUFFIXES = re.compile(
    r'(^id$|_id$|_pk$|_key$|_code$|_no$|_num$|编号$|编码$|标识$|代码$|主键$)',
    re.IGNORECASE,
)
_FK_PATTERN = re.compile(
    r'(_id$|_fk$|_ref$|_code$|_no$|外键|关联)',
    re.IGNORECASE,
)
_TIMESTAMP_PATTERN = re.compile(
    r'(date|time|_at$|_on$|日期|时间|创建|修改|更新)',
    re.IGNORECASE,
)
_PLACEHOLDER_VALUES = frozenset([
    'n/a', 'na', 'null', 'none', 'undefined', '-', '.', '--', '/', '无', '暂无',
])


def _is_likely_identifier(col_name: str, values: List[Any], total: int) -> bool:
    """判断字段是否可能是标识符/主键"""
    if _ID_SUFFIXES.search(col_name):
        non_null = [v for v in values if v is not None and str(v).strip()]
        if non_null:
            unique_rate = len(set(str(v) for v in non_null)) / len(non_null)
            return unique_rate >= 0.95
    return False


def _is_likely_fk(col_name: str, values: List[Any]) -> bool:
    """判断字段是否可能是外键"""
    if _FK_PATTERN.search(col_name):
        non_null = [v for v in values if v is not None and str(v).strip()]
        if non_null:
            unique_rate = len(set(str(v) for v in non_null)) / len(non_null)
            return 0.01 < unique_rate < 0.95
    return False


def _is_likely_enum(col_name: str, values: List[Any], threshold: int = 30) -> bool:
    """判断字段是否为枚举值（去重后种类数 <= threshold）"""
    non_null = [str(v).strip() for v in values if v is not None and str(v).strip()]
    if not non_null:
        return False
    distinct = set(non_null)
    return len(distinct) <= threshold


def _is_likely_timestamp(col_name: str) -> bool:
    return bool(_TIMESTAMP_PATTERN.search(col_name))


def _is_placeholder(value: Any) -> bool:
    if value is None:
        return True
    s = str(value).strip()
    return not s or s.lower() in _PLACEHOLDER_VALUES


def _field_has_semantic_name(col_name: str) -> bool:
    """字段名是否有语义信息（非纯自动生成的 col_0 之类）"""
    if re.match(r'^(col_?\d+|field_?\d+|f\d+|column_?\d+|unnamed|var\d+)$', col_name, re.IGNORECASE):
        return False
    return len(col_name) >= 2


def _find_shared_fields(all_columns: Dict[str, List[str]]) -> Dict[str, List[str]]:
    """在所有表之间寻找同名字段（潜在关联依据）"""
    field_to_tables: Dict[str, List[str]] = {}
    for tbl, cols in all_columns.items():
        for c in cols:
            cn = c.lower().strip()
            if cn not in ('id', 'created_at', 'updated_at', 'status', 'remark', 'create_time', 'update_time'):
                field_to_tables.setdefault(cn, []).append(tbl)
    return {f: tbls for f, tbls in field_to_tables.items() if len(tbls) >= 2}


# ────────────────────── 核心服务 ──────────────────────

class DataQualityAssessmentService:
    """面向本体建模的数据质量评估服务

    评估数据是否能支撑本体建模，而非通用数据质量检查。
    """

    def __init__(self):
        self._history: Dict[str, List[QualityReport]] = {}

    def assess_data_quality(
        self,
        project_id: str,
        data: Dict[str, List[Dict[str, Any]]],
        rules: Optional[List[Dict[str, Any]]] = None,
        schema_metadata: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> QualityReport:
        """评估数据质量。

        schema_metadata: 从 TableSchema DB 读取的 DDL 元数据（由调用方通过
        schema_service.get_table_ddl_metadata 获取），格式为
        {table_name: {primary_keys, foreign_keys, columns, table_comment, row_count}}。
        传入后可显著提升主键/外键/语义识别准确率，空表也能正常评估。
        """
        start_time = datetime.now()
        report_id = f"qr_{start_time.strftime('%Y%m%d%H%M%S')}"
        schema_metadata = schema_metadata or {}

        # 收集所有表的列名，用于跨表关系推断
        all_columns: Dict[str, List[str]] = {}
        for table_name, rows in data.items():
            meta = schema_metadata.get(table_name, {})
            if rows:
                all_columns[table_name] = list(rows[0].keys())
            elif meta.get("columns"):
                all_columns[table_name] = [
                    c.get("name") or c.get("column_name", f"col_{i}")
                    for i, c in enumerate(meta["columns"])
                ]

        shared_fields = _find_shared_fields(all_columns)

        # 从 DDL 外键构建跨表关联映射
        ddl_fk_targets: Dict[str, set] = {}
        for tbl, meta in schema_metadata.items():
            for fk in meta.get("foreign_keys", []):
                ref = fk.get("referenced_table")
                if ref:
                    ddl_fk_targets.setdefault(tbl, set()).add(ref)

        # 构建跨表值索引：column_values[table][col] = set(非空值)
        column_values: Dict[str, Dict[str, set]] = {}
        for tbl, rows_list in data.items():
            column_values[tbl] = {}
            for row in (rows_list or []):
                for col, val in row.items():
                    if val is not None and str(val).strip():
                        column_values[tbl].setdefault(col, set()).add(str(val).strip())

        # 值交集分析：找出不同表之间值有显著重叠的列对
        # value_overlaps[table] = [(本表列, 对方表, 对方列, 重叠率), ...]
        value_overlaps: Dict[str, List[tuple]] = {}
        table_names = list(column_values.keys())
        for i, tbl_a in enumerate(table_names):
            for col_a, vals_a in column_values[tbl_a].items():
                if len(vals_a) < 3:
                    continue
                for tbl_b in table_names[i + 1:]:
                    for col_b, vals_b in column_values[tbl_b].items():
                        if len(vals_b) < 3:
                            continue
                        overlap = vals_a & vals_b
                        if len(overlap) < 2:
                            continue
                        smaller = min(len(vals_a), len(vals_b))
                        overlap_ratio = len(overlap) / smaller
                        if overlap_ratio >= 0.3:
                            value_overlaps.setdefault(tbl_a, []).append(
                                (col_a, tbl_b, col_b, overlap_ratio, len(overlap))
                            )
                            value_overlaps.setdefault(tbl_b, []).append(
                                (col_b, tbl_a, col_a, overlap_ratio, len(overlap))
                            )

        table_qualities = []
        all_issues = []
        dim_totals = {
            "identifiability": [],
            "relationship": [],
            "semantic_clarity": [],
            "completeness": [],
        }

        for table_name, rows in data.items():
            table_meta = schema_metadata.get(table_name, {})
            tq = self._assess_table(
                table_name, rows, all_columns, shared_fields,
                table_meta=table_meta, ddl_fk_targets=ddl_fk_targets,
                value_overlaps=value_overlaps.get(table_name, []),
            )
            table_qualities.append(tq)
            all_issues.extend(tq.issues)

            dim_totals["identifiability"].append(tq.identifiability)
            dim_totals["relationship"].append(tq.relationship)
            dim_totals["semantic_clarity"].append(tq.semantic_clarity)
            dim_totals["completeness"].append(tq.completeness)

        # 全局维度分数
        dimension_scores = {}
        for dim, scores in dim_totals.items():
            dimension_scores[dim] = round(sum(scores) / len(scores), 1) if scores else 0

        # 综合评分：基于维度分数 + issue 严重度分布 + 表规模上下文
        overall_score, quality_level = self._compute_overall_assessment(
            dimension_scores, all_issues, len(table_qualities)
        )

        completed_at = datetime.now()

        report = QualityReport(
            report_id=report_id,
            project_id=project_id,
            overall_score=overall_score,
            quality_level=quality_level,
            dimension_scores=dimension_scores,
            tables=table_qualities,
            all_issues=all_issues,
            summary=self._generate_summary(table_qualities, all_issues, shared_fields),
            started_at=start_time,
            completed_at=completed_at,
            duration_seconds=(completed_at - start_time).total_seconds(),
        )

        self._history.setdefault(project_id, []).append(report)

        logger.info(
            f"Ontology-readiness assessment: {report_id}, "
            f"Score={overall_score}, Level={quality_level.value}, "
            f"Issues={len(all_issues)}"
        )
        return report

    # ─── 表级评估 ───

    def _assess_table(
        self,
        table_name: str,
        rows: List[Dict[str, Any]],
        all_columns: Dict[str, List[str]],
        shared_fields: Dict[str, List[str]],
        table_meta: Optional[Dict[str, Any]] = None,
        ddl_fk_targets: Optional[Dict[str, set]] = None,
        value_overlaps: Optional[List[tuple]] = None,
    ) -> TableQuality:
        table_meta = table_meta or {}
        ddl_fk_targets = ddl_fk_targets or {}
        value_overlaps = value_overlaps or []
        ddl_pks = table_meta.get("primary_keys", [])
        ddl_fks = table_meta.get("foreign_keys", [])
        ddl_columns = table_meta.get("columns", [])
        ddl_comment = table_meta.get("table_comment", "")
        ddl_col_map = {
            (c.get("name") or c.get("column_name", "")): c
            for c in ddl_columns
        }

        # 确定列名列表（优先从数据行，其次从 DDL）
        if rows:
            columns = list(rows[0].keys())
        elif ddl_columns:
            columns = [c.get("name") or c.get("column_name", f"col_{i}") for i, c in enumerate(ddl_columns)]
        else:
            return TableQuality(
                table_name=table_name,
                quality_level=QualityLevel.CRITICAL,
            )

        row_count = len(rows)
        field_qualities = []
        all_issues: List[QualityIssue] = []

        identifier_fields = []
        fk_fields = []
        enum_fields = []

        for col in columns:
            values = [row.get(col) for row in rows] if rows else []
            col_meta = ddl_col_map.get(col, {})
            fq = self._assess_field(table_name, col, values, col_meta=col_meta, ddl_pks=ddl_pks)
            field_qualities.append(fq)
            all_issues.extend(fq.issues)

            if fq.is_identifier:
                identifier_fields.append(col)
            if fq.is_foreign_key:
                fk_fields.append(col)
            if fq.is_enum:
                enum_fields.append(col)

        # DDL 外键字段也加入（即使数据推断没识别出来）
        ddl_fk_cols = {fk.get("column") for fk in ddl_fks if fk.get("column")}
        for col in ddl_fk_cols:
            if col not in fk_fields:
                fk_fields.append(col)

        # ── 维度 1: 实体可识别性 ──
        if ddl_pks:
            identifiability = 100.0
            identifier_fields = ddl_pks
        elif identifier_fields:
            identifiability = 100.0
        else:
            high_unique = [f for f in field_qualities
                          if f.total_count > 0 and f.unique_count / max(f.total_count - f.null_count, 1) >= 0.95]
            if high_unique:
                identifiability = 70.0
                all_issues.append(QualityIssue(
                    issue_id=f"issue_{table_name}_weak_identifier",
                    dimension=QualityDimension.IDENTIFIABILITY,
                    table_name=table_name,
                    column_name=", ".join(f.column_name for f in high_unique[:3]),
                    issue_type="weak_identifier",
                    description=f"该表没有明确的主键，系统根据数据唯一性推测了可能的标识字段",
                    severity="low",
                    affected_count=len(high_unique),
                    affected_percentage=0,
                    recommendation="建议确认业务主键字段并在数据库中声明",
                    detail={
                        "explanation": (
                            f"数据库 DDL 中未定义 PRIMARY KEY 约束。系统分析了每个字段的数据唯一性，"
                            f"发现字段 {', '.join(f.column_name for f in high_unique[:5])} 的值具有较高唯一性，"
                            f"可能适合作为该表的标识字段。\n"
                            f"但由于没有明确声明，建模时无法确定哪个字段是真正的业务主键。\n"
                            f"建议：在数据库中为该表添加 PRIMARY KEY 约束，或确认哪个字段是业务主键。"
                        ),
                    },
                ))
            else:
                identifiability = 30.0
                all_issues.append(QualityIssue(
                    issue_id=f"issue_{table_name}_no_identifier",
                    dimension=QualityDimension.IDENTIFIABILITY,
                    table_name=table_name,
                    column_name="",
                    issue_type="no_identifier",
                    description=f"该表缺少主键，且未找到可作为唯一标识的字段",
                    severity="high",
                    affected_count=len(columns),
                    affected_percentage=0,
                    recommendation="请在数据库中声明主键，或添加唯一标识列",
                    detail={
                        "explanation": (
                            f"数据库 DDL 中未定义 PRIMARY KEY 约束。系统进一步分析了该表全部 {len(columns)} 个字段的数据，"
                            f"发现所有字段的值都存在重复，没有任何一个字段能唯一标识每条记录。\n"
                            f"这意味着建模时无法确定该表的实体标识，可能导致数据去重和关联出现问题。\n"
                            f"建议：为该表添加一个能唯一标识每条记录的字段（如自增 ID 或业务编码），并声明为 PRIMARY KEY。"
                        ),
                    },
                ))

        # ── 维度 2: 关系可推断性 ──
        cross_links = [f for f in columns if f.lower().strip() in shared_fields]
        ddl_fk_count = len(ddl_fk_cols)
        inferred_fk_count = len([f for f in fk_fields if f not in ddl_fk_cols])
        ddl_ref_count = len(ddl_fk_targets.get(table_name, set()))

        # 值交集关联：不同表列之间数据值有显著重叠
        # value_overlaps 格式: [(本表列, 对方表, 对方列, 重叠率, 重叠数量), ...]
        value_link_count = len(value_overlaps)

        relation_evidence = ddl_fk_count + inferred_fk_count + len(cross_links) + ddl_ref_count + value_link_count

        if relation_evidence >= 3:
            relationship = 100.0
        elif relation_evidence >= 1:
            relationship = 70.0
            explanation_parts = [
                f"系统通过四种方式检查该表与其他表的关联：数据库外键定义、字段名推断、跨表同名字段匹配、以及数据值交集分析。",
            ]
            findings = []
            if ddl_fk_count == 0:
                findings.append("数据库中没有为该表定义外键约束")
            else:
                findings.append(f"数据库中定义了 {ddl_fk_count} 个外键")
            if inferred_fk_count == 0:
                findings.append("字段命名模式中也未推断出外键关系")
            else:
                findings.append(f"根据字段命名模式推断出 {inferred_fk_count} 个可能的外键")
            if cross_links:
                findings.append(f"字段 {', '.join(cross_links[:5])} 在其他表中也存在同名字段")
            if value_overlaps:
                top_overlaps = sorted(value_overlaps, key=lambda x: x[3], reverse=True)[:3]
                for col_a, tbl_b, col_b, ratio, count in top_overlaps:
                    if col_a == col_b:
                        findings.append(f"字段 {col_a} 的值与表 {tbl_b} 的同名字段有 {count} 个相同值（重叠率 {ratio:.0%}），数据层面存在关联")
                    else:
                        findings.append(f"字段 {col_a} 的值与表 {tbl_b}.{col_b} 有 {count} 个相同值（重叠率 {ratio:.0%}），可能存在隐含关联")
            if ddl_ref_count > 0:
                findings.append(f"有 {ddl_ref_count} 张其他表通过外键引用了该表")
            explanation_parts.append("检查结果：" + "；".join(findings) + "。")
            if not value_overlaps and cross_links and ddl_fk_count == 0:
                explanation_parts.append(f"由于仅靠同名字段（{', '.join(cross_links[:3])}）推断关系不够可靠（可能只是命名巧合），建模时可能无法自动建立该表与其他表的关系。")
            elif value_overlaps and ddl_fk_count == 0:
                explanation_parts.append("虽然没有显式外键定义，但数据值的重叠表明这些表之间很可能存在业务关联。")
            explanation_parts.append("建议：如果该表确实与其他表有业务关联，可以在数据库中添加外键约束，或确认关联字段的命名规范。")

            all_issues.append(QualityIssue(
                issue_id=f"issue_{table_name}_limited_relations",
                dimension=QualityDimension.RELATIONSHIP,
                table_name=table_name,
                column_name=", ".join(fk_fields[:2] + cross_links[:2]),
                issue_type="limited_relations",
                description=f"该表与其他表的关联较弱，建模时可能难以自动推断关系",
                severity="low",
                affected_count=relation_evidence,
                affected_percentage=0,
                recommendation="检查是否有未识别的外键字段或业务关联",
                detail={
                    "explanation": "\n".join(explanation_parts),
                },
            ))
        else:
            relationship = 30.0
            isolated_explanation = (
                f"系统通过四种方式检查该表与其他表的关联：数据库外键定义、字段名推断、跨表同名字段匹配、以及数据值交集分析。\n"
                f"检查结果：数据库中没有为该表定义外键约束；字段命名模式中未推断出外键关系；"
                f"该表的字段名在其他表中均未出现；采样数据的值也未与其他表产生交集。\n"
                f"这意味着在自动建模时，该表将成为一个孤立节点，无法与其他表建立关系连接。\n"
                f"建议：如果该表是独立的配置表或字典表，可以忽略此问题；否则请确认是否缺少外键定义或业务关联字段。"
            )
            all_issues.append(QualityIssue(
                issue_id=f"issue_{table_name}_isolated",
                dimension=QualityDimension.RELATIONSHIP,
                table_name=table_name,
                column_name="",
                issue_type="isolated_table",
                description=f"该表未发现与其他表的关联，建模时可能成为孤立节点",
                severity="medium",
                affected_count=0,
                affected_percentage=0,
                recommendation="检查该表是否有外键或与其他表共享的业务编码字段",
                detail={
                    "explanation": isolated_explanation,
                },
            ))

        # ── 维度 3: 字段语义清晰度 ──
        # DDL 中有 comment 的字段视为语义清晰
        semantic_named = 0
        for fq in field_qualities:
            col_info = ddl_col_map.get(fq.column_name, {})
            has_comment = bool(col_info.get("comment", "").strip())
            has_semantic_name = _field_has_semantic_name(fq.column_name)
            if has_comment or has_semantic_name:
                semantic_named += 1

        semantic_clarity = (semantic_named / len(columns) * 100) if columns else 0
        if semantic_clarity < 70:
            unclear_cols = [
                fq.column_name for fq in field_qualities
                if not _field_has_semantic_name(fq.column_name)
                and not ddl_col_map.get(fq.column_name, {}).get("comment", "").strip()
            ]
            all_issues.append(QualityIssue(
                issue_id=f"issue_{table_name}_unclear_fields",
                dimension=QualityDimension.SEMANTIC_CLARITY,
                table_name=table_name,
                column_name=", ".join(unclear_cols[:5]),
                issue_type="unclear_field_names",
                description=f"该表有 {len(unclear_cols)} 个字段含义不明确，影响自动语义推断",
                severity="medium",
                affected_count=len(unclear_cols),
                affected_percentage=len(unclear_cols) / len(columns) * 100 if columns else 0,
                sample_values=unclear_cols[:5],
                recommendation="建议为这些字段添加中文注释或使用有意义的字段名",
                detail={
                    "explanation": (
                        f"系统检查了该表 {len(columns)} 个字段的可读性：字段名是否有明确含义、数据库中是否有注释说明。\n"
                        f"结果发现 {len(unclear_cols)} 个字段（如 {', '.join(unclear_cols[:3])}）的名称无法直接理解其业务含义"
                        f"（可能是缩写或代号），且数据库中也没有注释说明。\n"
                        f"当前语义清晰度为 {semantic_clarity:.0f}%（低于 70% 的合格线），这会影响 AI 自动推断字段含义的准确性。\n"
                        f"建议：在数据库中为这些字段添加 COMMENT 注释，或使用更具描述性的字段名。"
                    ),
                },
            ))
        elif semantic_clarity < 90:
            unclear_cols = [
                fq.column_name for fq in field_qualities
                if not _field_has_semantic_name(fq.column_name)
                and not ddl_col_map.get(fq.column_name, {}).get("comment", "").strip()
            ]
            if unclear_cols:
                all_issues.append(QualityIssue(
                    issue_id=f"issue_{table_name}_partial_unclear",
                    dimension=QualityDimension.SEMANTIC_CLARITY,
                    table_name=table_name,
                    column_name=", ".join(unclear_cols[:5]),
                    issue_type="partial_unclear_fields",
                    description=f"该表有 {len(unclear_cols)} 个字段语义不够清晰，可能影响建模准确性",
                    severity="low",
                    affected_count=len(unclear_cols),
                    affected_percentage=len(unclear_cols) / len(columns) * 100 if columns else 0,
                    sample_values=unclear_cols[:5],
                    recommendation="建议补充字段注释以提升语义推断准确度",
                ))

        # ── 维度 4: 建模数据完备性 ──
        if not rows:
            # 空表：有 DDL 元数据就给基准分，无数据不影响结构评估
            meta_row_count = table_meta.get("row_count", 0) or 0
            if meta_row_count > 0:
                key_completeness = 80.0
            else:
                key_completeness = 50.0
                all_issues.append(QualityIssue(
                    issue_id=f"issue_{table_name}_empty_table",
                    dimension=QualityDimension.COMPLETENESS,
                    table_name=table_name,
                    column_name="",
                    issue_type="empty_table",
                    description=f"该表当前无数据，建模评估仅基于表结构定义",
                    severity="low",
                    affected_count=0,
                    affected_percentage=0,
                    # 空表是**正常数据状态**（用户口径 2026-11-06）：如实说明分值依据，但不要求用户先补数据，
                    # 也不暗示同步需要先确认数据写入（数据条件不阻断发布与同步）。
                    recommendation="空表是正常数据状态：不影响本体结构建模，也不阻断发布与同步，无需为此处理",
                    detail={
                        "explanation": (
                            f"该表在数据库中存在结构定义但当前没有任何数据行，系统仅能基于字段定义进行评估。\n"
                            f"空表属于正常情况（尤其新建或尚未开始写入的表），不影响本体结构建模，"
                            f"也不影响发布与数据同步；后续有数据后可重新评估。"
                        ),
                    },
                ))
        else:
            key_fields = [f for f in field_qualities if f.is_identifier or f.is_foreign_key]
            if key_fields:
                key_completeness = sum(f.completeness for f in key_fields) / len(key_fields)
            else:
                key_completeness = sum(f.completeness for f in field_qualities) / len(field_qualities) if field_qualities else 0

            for fq in field_qualities:
                if (fq.is_identifier or fq.is_foreign_key) and fq.completeness < 90:
                    null_pct = (fq.null_count / fq.total_count * 100) if fq.total_count else 0
                    all_issues.append(QualityIssue(
                        issue_id=f"issue_{table_name}_{fq.column_name}_key_null",
                        dimension=QualityDimension.COMPLETENESS,
                        table_name=table_name,
                        column_name=fq.column_name,
                        issue_type="key_field_null",
                        description=f"关键字段 '{fq.column_name}' 有 {null_pct:.1f}% 的数据为空，可能导致关系断裂",
                        severity="high" if null_pct > 30 else "medium",
                        affected_count=fq.null_count,
                        affected_percentage=null_pct,
                        recommendation="该字段用于实体标识或关系连接，空值需要填补或排除",
                        detail={
                            "explanation": (
                                f"该字段是{'主键/标识字段' if fq.is_identifier else '外键/关联字段'}，"
                                f"在建模中用于{'唯一标识每条记录' if fq.is_identifier else '连接不同表之间的关系'}。\n"
                                f"当前该字段有 {fq.null_count} 条记录为空（共 {fq.total_count} 条，空值率 {null_pct:.1f}%）。\n"
                                f"空值会导致对应的{'实体无法被唯一识别' if fq.is_identifier else '表间关系无法建立'}，影响建模完整性。\n"
                                f"建议：填补空值、设置默认值，或在建模时排除空值记录。"
                            ),
                        },
                    ))

        overall = (
            identifiability * 0.30 +
            relationship * 0.25 +
            semantic_clarity * 0.25 +
            key_completeness * 0.20
        )

        return TableQuality(
            table_name=table_name,
            identifiability=identifiability,
            relationship=relationship,
            semantic_clarity=semantic_clarity,
            completeness=key_completeness,
            overall_score=round(overall),
            quality_level=self._get_quality_level(overall),
            fields=field_qualities,
            issues=all_issues,
            row_count=row_count or (table_meta.get("row_count") or 0),
            column_count=len(columns),
            has_identifier=bool(ddl_pks or identifier_fields),
            identifier_fields=ddl_pks or identifier_fields,
            potential_fk_fields=fk_fields,
            enum_fields=enum_fields,
        )

    # ─── 字段级评估 ───

    def _assess_field(
        self,
        table_name: str,
        column_name: str,
        values: List[Any],
        col_meta: Optional[Dict[str, Any]] = None,
        ddl_pks: Optional[List[str]] = None,
    ) -> FieldQuality:
        col_meta = col_meta or {}
        ddl_pks = ddl_pks or []
        total_count = len(values)

        # DDL 层面判断
        is_ddl_pk = column_name in ddl_pks or col_meta.get("primary_key", False)
        is_ddl_fk = False  # FK 在表级处理
        has_comment = bool(col_meta.get("comment", "").strip())

        if total_count == 0:
            # 空表：仅基于 DDL 元数据推断
            is_id = is_ddl_pk or _ID_SUFFIXES.search(column_name) is not None
            is_fk = (not is_id) and _FK_PATTERN.search(column_name) is not None
            is_ts = _is_likely_timestamp(column_name)

            if is_id:
                inferred_type = "identifier"
            elif is_fk:
                inferred_type = "foreign_key"
            elif is_ts:
                inferred_type = "timestamp"
            else:
                inferred_type = "attribute"

            semantic = 100.0 if (has_comment or _field_has_semantic_name(column_name)) else 30.0

            return FieldQuality(
                column_name=column_name,
                table_name=table_name,
                identifiability=100.0 if is_ddl_pk else (70.0 if is_id else 0.0),
                semantic_clarity=semantic,
                completeness=0.0,
                overall_score=semantic * 0.5,
                is_identifier=is_id,
                is_foreign_key=is_fk,
                inferred_type=inferred_type,
            )

        non_null = [v for v in values if not _is_placeholder(v)]
        null_count = total_count - len(non_null)
        unique_count = len(set(str(v) for v in non_null)) if non_null else 0

        # 主键判断：DDL 优先，其次数据推断
        is_id = is_ddl_pk or _is_likely_identifier(column_name, values, total_count)
        is_fk = (not is_id) and _is_likely_fk(column_name, values)
        is_enum = (not is_id) and _is_likely_enum(column_name, values)
        is_ts = _is_likely_timestamp(column_name)

        if is_id:
            inferred_type = "identifier"
        elif is_fk:
            inferred_type = "foreign_key"
        elif is_enum:
            inferred_type = "enum"
        elif is_ts:
            inferred_type = "timestamp"
        else:
            inferred_type = "attribute"

        completeness = (len(non_null) / total_count * 100) if total_count else 0
        semantic = 100.0 if (has_comment or _field_has_semantic_name(column_name)) else 30.0

        identifiability = 0.0
        if is_ddl_pk:
            identifiability = 100.0
        elif is_id:
            unique_rate = unique_count / max(len(non_null), 1)
            identifiability = unique_rate * 100

        overall = completeness * 0.5 + semantic * 0.5

        issues: List[QualityIssue] = []

        # 占位符值检查 — 只对标识符和外键字段报告
        if is_id or is_fk:
            placeholder_count = sum(1 for v in values if v is not None and str(v).strip().lower() in _PLACEHOLDER_VALUES)
            if placeholder_count > 0:
                issues.append(QualityIssue(
                    issue_id=f"issue_{table_name}_{column_name}_placeholder",
                    dimension=QualityDimension.COMPLETENESS,
                    table_name=table_name,
                    column_name=column_name,
                    issue_type="placeholder_in_key",
                    description=f"关键字段 '{column_name}' 含有 {placeholder_count} 个无效占位值，影响实体识别",
                    severity="medium",
                    affected_count=placeholder_count,
                    affected_percentage=placeholder_count / total_count * 100,
                    sample_values=[str(v) for v in values if v is not None and str(v).strip().lower() in _PLACEHOLDER_VALUES][:5],
                    recommendation="这些占位值在建模时会被视为无效标识，请替换为真实值或标记为空",
                    detail={
                        "explanation": (
                            f"该字段中存在 {placeholder_count} 个占位值（如 'N/A'、'-'、'null' 等），"
                            f"共 {total_count} 条记录，占比 {placeholder_count / total_count * 100:.1f}%。\n"
                            f"这些值不是真实的业务数据，但也不是标准的空值（NULL），系统无法判断它们是有效数据还是缺失值。\n"
                            f"由于该字段是{'标识字段' if is_id else '关联字段'}，占位值会干扰实体识别和关系建立。\n"
                            f"建议：将占位值替换为真实数据，或设置为 NULL 以便系统正确识别缺失值。"
                        ),
                    },
                ))

        return FieldQuality(
            column_name=column_name,
            table_name=table_name,
            identifiability=identifiability,
            semantic_clarity=semantic,
            completeness=completeness,
            overall_score=overall,
            issues=issues,
            total_count=total_count,
            null_count=null_count,
            unique_count=unique_count,
            invalid_count=0,
            is_identifier=is_id,
            is_enum=is_enum,
            is_foreign_key=is_fk,
            inferred_type=inferred_type,
        )

    # ─── 工具方法 ───

    def _compute_overall_assessment(
        self,
        dimension_scores: Dict[str, float],
        issues: List[QualityIssue],
        table_count: int,
    ) -> tuple:
        """基于上下文的综合评分（同步 fallback，不依赖 LLM）。

        评分逻辑：
        1. 基础分 = 维度加权平均
        2. 严重度惩罚 = 根据 issue 占比和严重度分布扣分
           - critical 按比例重罚；high 中等惩罚；medium 轻罚；low 几乎不罚
           - 惩罚与 issue 占表比例挂钩，而非绝对数量
        3. 保证评级合理：大量 low issue 不会降到 poor/critical
        """
        weights = {
            "identifiability": 0.30,
            "relationship": 0.25,
            "semantic_clarity": 0.25,
            "completeness": 0.20,
        }
        base_score = sum(dimension_scores.get(d, 0) * w for d, w in weights.items())

        severity_counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
        for issue in issues:
            severity_counts[issue.severity] = severity_counts.get(issue.severity, 0) + 1

        tc = max(table_count, 1)
        # 各严重度的表影响比例（如10 critical / 218 tables = 4.6%）
        critical_ratio = severity_counts["critical"] / tc
        high_ratio = severity_counts["high"] / tc
        medium_ratio = severity_counts["medium"] / tc
        low_ratio = severity_counts["low"] / tc

        # 惩罚：按比例施加，每个严重度有独立的惩罚上限
        # critical: 比例 * 80，上限 35 分（即 >43% critical 就扣满）
        # high: 比例 * 40，上限 25 分
        # medium: 比例 * 15，上限 10 分
        # low: 比例 * 3，上限 5 分
        penalty = (
            min(35, critical_ratio * 80) +
            min(25, high_ratio * 40) +
            min(10, medium_ratio * 15) +
            min(5, low_ratio * 3)
        )

        final_score = round(max(0, min(100, base_score - penalty)))
        quality_level = self._get_quality_level(final_score)

        return final_score, quality_level

    def _get_quality_level(self, score: float) -> QualityLevel:
        if score >= 90:
            return QualityLevel.EXCELLENT
        elif score >= 75:
            return QualityLevel.GOOD
        elif score >= 60:
            return QualityLevel.ACCEPTABLE
        elif score >= 40:
            return QualityLevel.POOR
        else:
            return QualityLevel.CRITICAL

    def _generate_summary(
        self,
        table_qualities: List[TableQuality],
        issues: List[QualityIssue],
        shared_fields: Dict[str, List[str]],
    ) -> Dict[str, Any]:
        total_tables = len(table_qualities)
        total_rows = sum(t.row_count for t in table_qualities)
        total_fields = sum(t.column_count for t in table_qualities)

        tables_with_id = sum(1 for t in table_qualities if t.has_identifier)
        isolated_tables = sum(1 for t in table_qualities if t.relationship < 50)

        by_severity = {"critical": 0, "high": 0, "medium": 0, "low": 0}
        for issue in issues:
            by_severity[issue.severity] = by_severity.get(issue.severity, 0) + 1

        by_dimension = {}
        for issue in issues:
            dim = issue.dimension.value
            by_dimension[dim] = by_dimension.get(dim, 0) + 1

        return {
            "total_tables": total_tables,
            "total_rows": total_rows,
            "total_fields": total_fields,
            "total_issues": len(issues),
            "tables_with_identifier": tables_with_id,
            "isolated_tables": isolated_tables,
            "cross_table_links": len(shared_fields),
            "island_table_ratio": round(isolated_tables / total_tables * 100, 1) if total_tables else 0,
            "issues_by_severity": by_severity,
            "issues_by_dimension": by_dimension,
            "critical_tables": [t.table_name for t in table_qualities if t.quality_level == QualityLevel.CRITICAL],
            "poor_tables": [t.table_name for t in table_qualities if t.quality_level == QualityLevel.POOR],
        }

    def get_quality_trends(
        self,
        project_id: str,
        limit: int = 10
    ) -> List[Dict[str, Any]]:
        reports = self._history.get(project_id, [])
        reports = sorted(reports, key=lambda r: r.completed_at, reverse=True)[:limit]
        return [
            {
                "report_id": r.report_id,
                "overall_score": r.overall_score,
                "quality_level": r.quality_level.value,
                "total_issues": len(r.all_issues),
                "completed_at": r.completed_at.isoformat()
            }
            for r in reports
        ]

data_quality_service = DataQualityAssessmentService()
