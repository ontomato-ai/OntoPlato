"""SmartCSV 连接器 - SOFT + HARD 节点"""
import os
import pandas as pd
from typing import Any, Dict, List, Mapping, Optional
import binascii
from services.connectors.base import (
    BaseConnector,
    FormatDiagnosis,
    SemanticInferResult,
    InferredPK,
    InferredFK,
    InferredEnum,
    QualityIssue,
)
from app.log_config import get_logger
from services.field_type_contract import analyze_field_type

logger = get_logger(__name__)


def _csv_value_is_empty(value: Any) -> bool:
    """CSV 单元格"是不是空"的**实际形态**判定。

    2026-10-15 真机（20 万行 CSV 静默丢 133,334 行）：`pd.read_csv(..., dtype=object)` 把空字段
    读成 **float `nan`**（不是 `None`），而原实现只判 `value is None` → `null_count=0` →
    `nullable=False`（10 列全中）→ 空值被判"必填违规" → 整行被按"问题行"自动排除。
    空串/纯空白同样算空；`unique_count` 也必须排除空值（NaN 在集合里会各自算一个，虚高）。
    """
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


class SmartCSVConnector(BaseConnector):
    """Smart CSV 连接器（SOFT + HARD 节点）

    HARD: 读取文件字节、pandas 解析
    SOFT: diagnose_format() 推断编码/分隔符/header
    SOFT: infer_semantics() 推断主键/外键/枚举值
    """

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self._file_path: Optional[str] = config.get("file_path")
        self._manual_delimiter: Optional[str] = config.get("delimiter")
        self._manual_encoding: Optional[str] = config.get("encoding")
        self._manual_header: Optional[int] = config.get("header_row")
        self._df = None
        self._injected_diagnosis: Optional[FormatDiagnosis] = None
        self._injected_semantics: Optional[SemanticInferResult] = None

    def inject_llm_results(
        self,
        diagnosis: Optional[FormatDiagnosis] = None,
        semantics: Optional[SemanticInferResult] = None,
    ):
        """注入外部结构诊断结果。"""
        self._injected_diagnosis = diagnosis
        self._injected_semantics = semantics

    async def connect(self) -> bool:
        try:
            if self._file_path:
                await self._ensure_parsed()
                return self._df is not None
            return False
        except Exception as e:
            logger.error(f"CSV connect failed: {e}")
            return False

    async def _ensure_parsed(self):
        if self._df is not None:
            return
        if not self._file_path:
            return

        if self._injected_diagnosis:
            diag = self._injected_diagnosis
            self._df = pd.read_csv(
                self._file_path,
                encoding=diag.encoding,
                delimiter=diag.delimiter,
                header=diag.header_row,
                quotechar=diag.quote_char,
                on_bad_lines="skip",
                dtype=object,
            )
        elif self._manual_delimiter or self._manual_encoding:
            self._df = pd.read_csv(
                self._file_path,
                encoding=self._manual_encoding or "utf-8",
                delimiter=self._manual_delimiter,
                header=self._manual_header if self._manual_header is not None else "infer",
                dtype=object,
            )
        else:
            # 编码按内容探测（GBK/GB18030 现场文件很常见）：以前硬编码 utf-8，
            # 一份 GBK 台账会让整条导入链路报 0xbf 非法起始字节。
            from services.text_encoding import detect_text_encoding

            self._df = pd.read_csv(
                self._file_path,
                encoding=detect_text_encoding(self._file_path),
                dtype=object,
            )

    def _declared_field_names(self) -> Dict[str, str]:
        """按数据源声明的表头结构取「字段名 → 中文业务名」。

        2026-10-15（真机数据源 481/482）：CSV 走 onboard 路径时列由 `columns=from_source`
        从连接器取，而连接器只给 `comment=""`；结构验收要求"每个字段都有语义名"，
        于是验收失败 → `schema_recognition_incomplete` → **`fetch_schemas` 读不到表**
        （AI 看不到自己刚导入的数据源）。声明的第 2 行本来就是中文名，这里确定性地补上。
        """
        layout = self.config.get("template_layout")
        if not isinstance(layout, Mapping):
            return {}
        header_row = layout.get("header_row") or 1
        display_row = layout.get("display_row")
        if not display_row:
            return {}
        rows = self._read_all_raw_rows()
        header_index, display_index = int(header_row) - 1, int(display_row) - 1
        if not (0 <= header_index < len(rows)) or not (0 <= display_index < len(rows)):
            return {}
        headers = self._unique_header_names(list(rows[header_index]))
        display_values = list(rows[display_index])
        mapped: Dict[str, str] = {}
        for index, name in enumerate(headers):
            if index >= len(display_values):
                continue
            text = "" if display_values[index] is None else str(display_values[index]).strip()
            if text:
                mapped[name] = text
        return mapped

    def _declared_data_start_row(self) -> Optional[int]:
        """声明里的数据起始行（1-based）；没声明就返回 None。"""
        layout = self.config.get("template_layout")
        if not isinstance(layout, Mapping):
            return None
        value = layout.get("data_start_row")
        try:
            start = int(value)
        except (TypeError, ValueError):
            return None
        return start if start > 0 else None

    async def fetch_schemas(self) -> List[Dict[str, Any]]:
        await self._ensure_parsed()
        if self._df is None:
            return []

        declared_names = self._declared_field_names()
        declared_start = self._declared_data_start_row()
        # 声明了数据起始行时，行数按声明算（默认解析会把表头行也当数据）
        declared_total = None
        if declared_start:
            raw_rows = self._read_all_raw_rows()
            declared_total = max(0, len(raw_rows) - declared_start + 1)

        columns = []
        # `_df` 的第 0 行是「表头行的**下一行**」（pandas 吃掉了表头行本身），因此列统计的数据起点
        # 是 `declared_start - header_row - 1`。原实现写死 `declared_start - 1`，三行表头时
        # 少算一行（真机 20 万行实测列统计只覆盖 199999 行），null_rate/unique_rate 系统性偏移。
        header_row = 1
        injected = self._injected_diagnosis
        if injected is not None and getattr(injected, "header_row", None):
            try:
                header_row = max(1, int(injected.header_row))
            except (TypeError, ValueError):
                header_row = 1
        data_offset = max(0, declared_start - header_row - 1) if declared_start else 0
        for col in self._df.columns:
            values = self._df[col].tolist()
            if declared_total is not None and declared_start:
                values = values[data_offset:]
            type_evidence = analyze_field_type(
                values,
                source_kind="csv",
            )
            total = len(values)
            null_count = int(sum(1 for value in values if _csv_value_is_empty(value)))
            unique_vals = {value for value in values if not _csv_value_is_empty(value)}
            col_def = {
                "name": col,
                "type": type_evidence["recommended_type"],
                "data_type": type_evidence["recommended_type"],
                "type_evidence": type_evidence,
                "type_validation_status": type_evidence["status"],
                "comment": declared_names.get(str(col), ""),
                "business_name": declared_names.get(str(col), ""),
                # 2026-10-15：**不再**用"采样里有没有空值"推断 NOT NULL——文件源无法声明 NOT NULL，
                # 而"推断出来的 NOT NULL + 空值"会被判成必填违规（真机：20 万行 CSV 的末列
                # `remark` 有 13.3 万空值，整批行被自动排除）。空值事实仍在 null_count/null_rate/
                # type_evidence 里如实保留，供模型判断，但不当约束用。
                "nullable": True,
                "primary_key": False,
                "null_count": null_count,
                "null_rate": null_count / total if total > 0 else 0,
                "unique_count": len(unique_vals),
                "unique_rate": len(unique_vals) / total if total > 0 else 0,
            }
            self._apply_semantics(col_def)
            columns.append(col_def)

        table_name = (
            str(self.config.get("name") or "").strip()
            or os.path.splitext(os.path.basename(self._file_path or ""))[0]
            or "csv_data"
        )
        # 去掉归一化导入副本的后缀（`<名>.ingest.csv`）：平台写结构时的技术名是 `<名>`，
        # 两边必须同口径，否则 `columns=from_source` 的布局决策匹配不上来源表。
        if table_name.lower().endswith(".ingest"):
            table_name = table_name[: -len(".ingest")]
        row_count = declared_total if declared_total is not None else len(self._df)
        return [{
            "table_name": table_name,
            "comment": f"CSV data ({row_count} rows, {len(self._df.columns)} columns)",
            "columns": columns,
            "foreign_keys": self._get_foreign_keys(),
            "row_count": row_count,
            "semantic_confidence": (
                self._injected_semantics.confidence if self._injected_semantics else None
            ),
        }]

    async def fetch_schema(self, table_name: str) -> Optional[Dict[str, Any]]:
        schemas = await self.fetch_schemas()
        return schemas[0] if schemas else None

    def _apply_semantics(self, col_def: Dict):
        if not self._injected_semantics:
            return
        sem = self._injected_semantics
        name = col_def["name"]
        if sem.primary_key and sem.primary_key.field == name:
            col_def["primary_key"] = True
        for enum in sem.enums:
            if enum.field == name:
                col_def["enum_values"] = enum.values
        if name in sem.field_meanings:
            col_def["business_name"] = sem.field_meanings[name]
        for issue in sem.quality_issues:
            if issue.field == name:
                col_def["quality_issue"] = issue.issue

    def _get_foreign_keys(self) -> List[Dict]:
        if not self._injected_semantics:
            return []
        return [
            {
                "column": fk.from_field,
                "referenced_table": fk.to_table_hint or "unknown",
                "referenced_column": fk.to_field_hint or "unknown",
            }
            for fk in self._injected_semantics.foreign_keys
        ]

    async def preview_data(
        self, table_name: str, limit: int = 100, offset: int = 0
    ) -> List[Dict[str, Any]]:
        if self._df is None:
            await self._ensure_parsed()
        end = None if limit is None else offset + limit
        return self._df.iloc[offset:end].to_dict("records")

    async def execute_query(
        self, query: str, params: tuple = None, limit: int = 1000
    ) -> List[Dict[str, Any]]:
        return await self.preview_data("", limit=limit)

    async def read_raw_bytes(self) -> bytes:
        """HARD 节点：读取原始字节流（供 Harness 工具或解析器诊断用）"""
        if not self._file_path:
            return b""
        file_size = os.path.getsize(self._file_path)
        with open(self._file_path, "rb") as f:
            return f.read(min(8192, file_size))

    #: `iter_all_rows` 每批行数（与 Excel 连接器一致）
    ITER_BATCH_SIZE = 500

    def _read_all_raw_rows(self) -> List[List[Any]]:
        """按诊断/手工配置把整份 CSV 读成「行 → 值列表」（表头行/数据起始行交给调用方判定）。

        2026-10-15（真机数据源 477）：CSV 原先没有 `iter_all_rows`，行物化退到 `preview_data`，
        而它不接受 `header_row`/`skiprows`（参数被 `_filter_callable_kwargs` 过滤掉）→ pandas 按
        默认 `header=0` 解析，**三行表头的第 2/3 行被当成数据落库**（4 行里 2 行是"商品编码""varchar"）。
        """
        encoding = self._manual_encoding
        delimiter = self._manual_delimiter
        if self._injected_diagnosis:
            encoding = encoding or self._injected_diagnosis.encoding
            delimiter = delimiter or self._injected_diagnosis.delimiter
        frame = pd.read_csv(
            self._file_path,
            encoding=encoding or "utf-8",
            delimiter=delimiter,
            header=None,
            dtype=object,
            on_bad_lines="skip",
        )
        rows: List[List[Any]] = []
        for values in frame.values.tolist():
            rows.append([None if (v is None or (isinstance(v, float) and pd.isna(v))) else v for v in values])
        return rows

    @staticmethod
    def _unique_header_names(values: List[Any]) -> List[str]:
        names: List[str] = []
        seen: Dict[str, int] = {}
        for index, value in enumerate(values):
            name = "" if value is None else str(value).strip()
            if not name:
                name = f"column_{index + 1}"
            if name in seen:
                seen[name] += 1
                name = f"{name}_{seen[name]}"
            else:
                seen[name] = 1
            names.append(name)
        return names

    def iter_all_rows(
        self,
        table_name: str = "",
        header_row: int = 0,
        skiprows: int = 0,
        skip_columns: list = None,
    ):
        """批量读取数据行（生成器），契约与 `SmartExcelConnector.iter_all_rows` 完全一致：
        `header_row` 是 1-based 的表头行，数据从 `max(skiprows+1, header_row+1)` 开始。
        """
        if not self._file_path:
            return
        rows = self._read_all_raw_rows()
        if not rows:
            return
        header_index = int(header_row) - 1 if header_row and int(header_row) > 0 else 0
        header_index = max(0, min(header_index, len(rows) - 1))
        header_values = self._unique_header_names(list(rows[header_index]))
        skip_set = set(skip_columns or [])
        active_indexes = [index for index in range(len(header_values)) if index not in skip_set]
        data_start = max(int(skiprows or 0) + 1, header_index + 2)
        batch: List[Dict[str, Any]] = []
        for row_values in rows[data_start - 1:]:
            row: Dict[str, Any] = {}
            for index in active_indexes:
                value = row_values[index] if index < len(row_values) else None
                row[header_values[index]] = value
            batch.append(row)
            if len(batch) >= self.ITER_BATCH_SIZE:
                yield batch
                batch = []
        if batch:
            yield batch

    async def close(self):
        self._df = None
