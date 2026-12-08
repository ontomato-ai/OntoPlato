"""Excel/CSV 文件解析器"""
import os
import io
import re
from typing import Dict, List, Any, Optional, Tuple
import pandas as pd
from datetime import datetime
from app.log_config import get_logger

logger = get_logger(__name__)


def _dedupe_column_name(name: str, seen: Dict[str, int]) -> str:
    """**纯函数**：把重复的列名去重成稳定且可读的名字（`x`、`x_2`、`x_3`…）。

    为什么需要（真机 `dds_zd_fault`）：Excel 导出的表头行里既有真字段名，也可能粘着数据值，
    于是 `<null>` 出现 6 次、日期/`0`/`200` 各 2 次。表结构契约要求同一张表内列名唯一，
    重名列名还会让 `df[col]` 返回 DataFrame（见 `get_schema` 的位置取列注释）。
    """
    key = str(name or "").strip() or "column"
    count = seen.get(key, 0) + 1
    seen[key] = count
    if count == 1:
        return key
    candidate = f"{key}_{count}"
    while candidate in seen:
        count += 1
        seen[key] = count
        candidate = f"{key}_{count}"
    seen[candidate] = 1
    return candidate


class FileParser:
    """Excel/CSV 文件解析器"""

    # 支持的文件类型
    SUPPORTED_TYPES = {
        ".xlsx": "excel",
        ".xls": "excel",
        ".csv": "csv",
        ".tsv": "csv",
    }

    # Excel sheet 参数
    SHEET_PARAMS = ["sheet_name", "sheet_index"]

    def __init__(self, file_path: str = None, content: bytes = None):
        """
        初始化解析器

        Args:
            file_path: 文件路径（本地文件）
            content: 文件内容（内存文件）
        """
        self.file_path = file_path
        self.content = content
        self._df: Optional[pd.DataFrame] = None
        self._file_type: Optional[str] = None
        self._excel_file: Optional[pd.ExcelFile] = None

    def close(self) -> None:
        """释放当前解析器持有的工作簿句柄。"""
        if self._excel_file is not None:
            self._excel_file.close()
            self._excel_file = None

    def __enter__(self) -> "FileParser":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def _get_excel_file(self) -> pd.ExcelFile:
        """在一次解析流程内复用工作簿，避免重复解压和扫描 xlsx。"""
        if self._excel_file is not None:
            return self._excel_file

        engine = "openpyxl"
        source: Any
        if self.file_path:
            if self.file_path.lower().endswith(".xls"):
                engine = "xlrd"
            source = self.file_path
        elif self.content:
            source = io.BytesIO(self.content)
        else:
            raise ValueError("Missing Excel file source")

        self._excel_file = pd.ExcelFile(source, engine=engine)
        return self._excel_file

    def list_sheet_names(self) -> List[str]:
        """列出 Excel 文件的 sheet 名称。"""
        file_type = self._file_type or self._detect_file_type()
        if file_type != "excel":
            return []
        try:
            workbook = self._get_excel_file()
            return list(workbook.sheet_names or [])
        except Exception as e:
            logger.warning(f"Failed to list sheet names: {e}")
            return []

    def _detect_file_type(self) -> str:
        """检测文件类型"""
        if self.file_path:
            ext = os.path.splitext(self.file_path)[1].lower()
            return self.SUPPORTED_TYPES.get(ext, "unknown")

        # 从文件名检测
        if self.content:
            # Read first few bytes to detect
            return "unknown"

        return "unknown"

    def _load_dataframe(
        self,
        sheet_name: Optional[str] = None,
        sheet_index: int = 0,
        encoding: str = "utf-8",
        delimiter: str = ",",
        nrows: Optional[int] = None
    ) -> pd.DataFrame:
        """加载 DataFrame
        
        Args:
            nrows: 限制读取的行数（不包括表头），用于大文件预览
        """
        # 如果指定了 nrows，不使用缓存（因为不同的 nrows 需要重新读取）
        if nrows is None and self._df is not None:
            return self._df

        try:
            if self.file_path:
                if self._file_type == "excel":
                    self._df = self._get_excel_file().parse(
                        sheet_name=sheet_name or sheet_index,
                        nrows=nrows
                    )
                elif self._file_type == "csv":
                    self._df = pd.read_csv(
                        self.file_path,
                        encoding=encoding,
                        delimiter=delimiter,
                        nrows=nrows
                    )
            elif self.content:
                # 从内存加载
                if self.content[:4] == b"PK\x03\x04":  # ZIP (xlsx)
                    self._df = self._get_excel_file().parse(
                        sheet_name=sheet_name or sheet_index,
                        nrows=nrows
                    )
                else:
                    # 尝试作为 CSV 解析
                    self._df = pd.read_csv(
                        io.BytesIO(self.content),
                        encoding=encoding,
                        delimiter=delimiter,
                        nrows=nrows
                    )

            # 清理列名（去除空格、特殊字符）
            if self._df is not None:
                self._df.columns = self._df.columns.str.strip().str.replace(r"\s+", "_", regex=True)

            return self._df

        except Exception as e:
            logger.error(f"Failed to load file: {e}")
            raise

    def _load_raw_preview_rows(
        self,
        sheet_name: Optional[str] = None,
        sheet_index: int = 0,
        encoding: str = "utf-8",
        delimiter: str = ",",
        sample_rows: int = 30,
    ) -> List[List[str]]:
        """按无表头模式读取前 N 行，供轻量布局检测使用。"""
        try:
            raw_df: Optional[pd.DataFrame] = None
            if self.file_path:
                if self._file_type == "excel":
                    raw_df = self._get_excel_file().parse(
                        sheet_name=sheet_name or sheet_index,
                        header=None,
                        dtype=object,
                        nrows=sample_rows,
                    )
                elif self._file_type == "csv":
                    raw_df = pd.read_csv(
                        self.file_path,
                        header=None,
                        dtype=object,
                        nrows=sample_rows,
                        encoding=encoding,
                        delimiter=delimiter,
                    )
            elif self.content:
                if self.content[:4] == b"PK\x03\x04":
                    raw_df = self._get_excel_file().parse(
                        sheet_name=sheet_name or sheet_index,
                        header=None,
                        dtype=object,
                        nrows=sample_rows,
                    )
                else:
                    raw_df = pd.read_csv(
                        io.BytesIO(self.content),
                        header=None,
                        dtype=object,
                        nrows=sample_rows,
                        encoding=encoding,
                        delimiter=delimiter,
                    )

            if raw_df is None:
                return []

            rows: List[List[str]] = []
            for record in raw_df.fillna("").values.tolist():
                rows.append([self._normalize_layout_cell(value) for value in record])
            return rows
        except Exception as e:
            logger.warning(f"Failed to load raw preview rows: {e}")
            return []

    @staticmethod
    def _normalize_layout_cell(value: Any) -> str:
        """归一化布局检测时使用的单元格值。"""
        if value is None or pd.isna(value):
            return ""
        if isinstance(value, (pd.Timestamp, datetime)):
            return value.isoformat()
        return str(value).strip()

    @staticmethod
    def _is_empty_layout_row(row: List[str]) -> bool:
        """判断一行是否为空白行。"""
        return all(not str(cell).strip() for cell in row)

    @staticmethod
    def _estimate_row_width(row: List[str]) -> int:
        """估算一行实际使用到的列宽。"""
        last_non_empty_index = -1
        for index, cell in enumerate(row):
            if str(cell).strip():
                last_non_empty_index = index
        return last_non_empty_index + 1 if last_non_empty_index >= 0 else 0

    @staticmethod
    def _looks_like_header_token(value: str) -> bool:
        """粗略判断一个值是否更像表头而不是数据值（只用于表头行打分，不是类型依据）。

        这里否定的是「明显是数据」的形态：纯数字、纯日期/时间（含日期+时间）。
        2026-09-17 补上日期+时间形态：原来 ``2024-01-05 08:30:00`` 既不匹配纯数字、
        也不匹配纯日期/纯时间，会被当成表头 token，让一行时间戳数据行拿到表头分。
        """
        text = (value or "").strip()
        if not text:
            return False
        if re.fullmatch(r"[-+]?\d+(\.\d+)?", text):
            return False
        if re.fullmatch(
            r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}"
            r"(?:[T\s]+\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?",
            text,
        ):
            return False
        if re.fullmatch(r"\d{1,2}:\d{1,2}(:\d{1,2})?", text):
            return False
        return True

    def _guess_header_row(
        self,
        segment_rows: List[List[str]],
        *,
        max_check_rows: int = 3,
    ) -> Tuple[Optional[int], float, List[str], Optional[int], Optional[int]]:
        """Use the shared bounded Excel layout detector for header selection.

        ``inspect_layout`` is also used to seed the uploaded-file preview. It
        must not use a separate three-row heuristic: a workbook may contain
        identifier-like data rows before its physical header. The shared
        detector is content-driven and is also used by schema refresh and
        physical row import, so all three paths report the same coordinates.

        Returns ``(header_offset, score, sample_headers, data_start_offset,
        display_offset)`` where offsets are 0-based relative to ``segment_rows``.
        ``data_start_offset``/``display_offset`` are preserved from the shared
        detector so multi-row headers (field name row + type row + Chinese label
        row) keep the correct data start instead of falling back to header+1.
        """
        if not segment_rows:
            return None, 0.0, [], None, None

        # Keep the historical guard for single-column blocks, for which there
        # is no reliable tabular header signal. ``max_check_rows`` remains a
        # compatibility parameter, but the shared detector intentionally sees
        # the complete bounded segment so late headers are not hidden.
        if not any(sum(1 for cell in row if cell) >= 2 for row in segment_rows):
            return None, 0.0, [], None, None

        try:
            from services.data_access_schema_refresh import detect_excel_header_layout

            header_row, data_start_row, display_row = detect_excel_header_layout(
                segment_rows
            )
            header_index = max(0, int(header_row) - 1)
            if header_index >= len(segment_rows):
                return None, 0.0, [], None, None
            header_values = [cell for cell in segment_rows[header_index] if cell]
            if len(header_values) < 2:
                return None, 0.0, [], None, None

            data_start_offset = (
                max(0, int(data_start_row) - 1) if data_start_row is not None else None
            )
            display_offset = (
                max(0, int(display_row) - 1) if display_row is not None else None
            )

            # The detector has already rejected data-like candidates. Keep a
            # bounded confidence value for the existing preview contract and
            # block ranking without introducing a second scoring algorithm.
            return (
                header_index,
                0.9,
                header_values[:8],
                data_start_offset,
                display_offset,
            )
        except Exception as exc:  # pragma: no cover - defensive fallback
            logger.debug("Shared Excel header detection unavailable: %s", exc)

        # Defensive fallback for unusual parser-only environments where the
        # schema-refresh module cannot be imported.
        best_index: Optional[int] = None
        best_score = 0.0
        best_headers: List[str] = []

        for row_index, row in enumerate(segment_rows[:max_check_rows]):
            non_empty = [cell for cell in row if cell]
            if len(non_empty) < 2:
                continue

            unique_ratio = len({cell.lower() for cell in non_empty}) / len(non_empty)
            header_like_ratio = sum(1 for cell in non_empty if self._looks_like_header_token(cell)) / len(non_empty)
            long_text_penalty = 0.15 if any(len(cell) > 40 for cell in non_empty) else 0.0
            score = (header_like_ratio * 0.65) + (unique_ratio * 0.35) - long_text_penalty

            if score > best_score:
                best_index = row_index
                best_score = score
                best_headers = non_empty[:8]

        if best_score < 0.55:
            return None, best_score, [], None, None
        return (
            best_index,
            best_score,
            best_headers,
            (best_index + 1) if best_index is not None else None,
            None,
        )

    @staticmethod
    def _score_layout_block(block: Dict[str, Any], *, total_blocks: int) -> float:
        """为候选块计算主块优先级分数。"""
        row_count = float(block.get("row_count") or 0)
        column_count = float(block.get("column_count") or 0)
        header_confidence = float(block.get("header_confidence") or 0)
        risk_flags = block.get("risk_flags") or []
        start_row = float(block.get("start_row") or 0)

        score = (row_count * 0.45) + (column_count * 0.3) + (header_confidence * 10)
        if "header_uncertain" in risk_flags:
            score -= 4
        if "column_width_inconsistent" in risk_flags:
            score -= 2
        if total_blocks > 1:
            score -= max(0, start_row - 1) * 0.05
        return round(score, 2)

    @staticmethod
    def _build_decision_reason(
        selected_block: Optional[Dict[str, Any]],
        *,
        total_blocks: int,
    ) -> List[str]:
        """生成人类可读的自动决策原因。"""
        if not selected_block:
            return ["未识别到稳定数据块，后续分析将退回默认整表预览结果"]

        reasons: List[str] = []
        if total_blocks > 1:
            reasons.append("检测到多个候选块，已自动选择综合得分最高的主数据块")
        else:
            reasons.append("当前样例更像单块标准表，已直接作为主数据块")

        if selected_block.get("header_row"):
            reasons.append(
                f"已自动判断第 {selected_block['header_row']} 行更像表头行，"
                f"置信度 {float(selected_block.get('header_confidence') or 0):.2f}"
            )
        else:
            reasons.append("未识别到稳定表头，已按无稳定表头场景继续处理")

        risk_flags = selected_block.get("risk_flags") or []
        if "column_width_inconsistent" in risk_flags:
            reasons.append("该块列宽存在波动，但仍优先选择数据更完整的候选块")
        if "header_uncertain" in risk_flags:
            reasons.append("该块表头不够稳定，后续 source_analysis 将继续自动修正字段判断")
        return reasons

    def inspect_layout(
        self,
        sheet_name: Optional[str] = None,
        sheet_index: int = 0,
        encoding: str = "utf-8",
        delimiter: str = ",",
        sample_rows: int = 30,
        header_row: Optional[int] = None,
    ) -> Dict[str, Any]:
        """对非标文件做保守版多区块布局检测。"""
        self._file_type = self._detect_file_type()
        if self._file_type not in {"excel", "csv"}:
            return {
                "inspected_rows": 0,
                "candidate_block_count": 0,
                "multi_block_detected": False,
                "risk_level": "low",
                "blocks": [],
                "notes": ["当前文件类型暂不启用多区块布局检测"],
            }

        rows = self._load_raw_preview_rows(
            sheet_name=sheet_name,
            sheet_index=sheet_index,
            encoding=encoding,
            delimiter=delimiter,
            sample_rows=sample_rows,
        )
        if not rows:
            return {
                "inspected_rows": 0,
                "candidate_block_count": 0,
                "multi_block_detected": False,
                "risk_level": "low",
                "blocks": [],
                "notes": ["未读取到可用于布局分析的样例行"],
            }

        blocks: List[Dict[str, Any]] = []
        start_index: Optional[int] = None
        current_rows: List[List[str]] = []

        def flush_block(end_index: int) -> None:
            nonlocal start_index, current_rows
            if start_index is None or not current_rows:
                start_index = None
                current_rows = []
                return

            header_offset, header_score, sample_headers, data_start_offset, display_offset = self._guess_header_row(current_rows)
            row_widths = [self._estimate_row_width(row) for row in current_rows if not self._is_empty_layout_row(row)]
            column_count = max(row_widths) if row_widths else 0
            risk_flags: List[str] = []
            if header_offset is None:
                risk_flags.append("header_uncertain")
            if len({width for width in row_widths if width > 0}) > 1:
                risk_flags.append("column_width_inconsistent")

            block = {
                "index": len(blocks),
                "start_row": start_index + 1,
                "end_row": end_index + 1,
                "row_count": len(current_rows),
                "column_count": column_count,
                "header_row": (start_index + header_offset + 1) if header_offset is not None else None,
                "data_start_row": (start_index + data_start_offset + 1) if data_start_offset is not None else None,
                "display_row": (start_index + display_offset + 1) if display_offset is not None else None,
                "header_confidence": round(header_score, 2),
                "sample_headers": sample_headers,
                "risk_flags": risk_flags,
            }
            blocks.append(block)
            start_index = None
            current_rows = []

        for row_index, row in enumerate(rows):
            if self._is_empty_layout_row(row):
                flush_block(row_index - 1)
                continue
            if start_index is None:
                start_index = row_index
            current_rows.append(row)

        flush_block(len(rows) - 1)

        multi_block_detected = len(blocks) > 1
        high_risk_block_count = sum(
            1 for block in blocks if "header_uncertain" in block.get("risk_flags", [])
        )
        risk_level = "low"
        if multi_block_detected or high_risk_block_count > 0:
            risk_level = "medium"
        if len(blocks) >= 3 or (multi_block_detected and high_risk_block_count > 0):
            risk_level = "high"

        notes: List[str] = []
        if multi_block_detected:
            notes.append("检测到多个候选数据块，系统将自动选择主数据块继续处理")
        if high_risk_block_count > 0:
            notes.append("部分候选块的表头位置不确定，系统将在后续分析阶段继续自动修正")
        if not notes:
            notes.append("当前样例更像单块标准表，系统将自动沿主链继续处理")

        scored_blocks: List[Dict[str, Any]] = []
        for block in blocks:
            block_copy = dict(block)
            block_copy["score"] = self._score_layout_block(block_copy, total_blocks=len(blocks))
            scored_blocks.append(block_copy)

        scored_blocks.sort(
            key=lambda item: (
                float(item.get("score") or 0),
                float(item.get("row_count") or 0),
                float(item.get("column_count") or 0),
            ),
            reverse=True,
        )
        selected_block = scored_blocks[0] if scored_blocks else None
        selected_block_index = selected_block.get("index") if selected_block else None
        decision_reason = self._build_decision_reason(selected_block, total_blocks=len(scored_blocks))

        return {
            "inspected_rows": len(rows),
            "candidate_block_count": len(blocks),
            "multi_block_detected": multi_block_detected,
            "risk_level": risk_level,
            "selected_block_index": selected_block_index,
            "selected_block": selected_block,
            "selected_header_row": selected_block.get("header_row") if selected_block else None,
            "selected_data_start_row": selected_block.get("data_start_row") if selected_block else None,
            "selected_display_row": selected_block.get("display_row") if selected_block else None,
            "decision_mode": "rule_based_auto_select",
            "decision_reason": decision_reason,
            "blocks": scored_blocks[:5],
            "notes": notes,
        }

    def parse(
        self,
        sheet_name: Optional[str] = None,
        sheet_index: int = 0,
        encoding: str = "utf-8",
        delimiter: str = ",",
        limit: Optional[int] = None,
        offset: int = 0,
        header_row: Optional[int] = None,
        data_start_row: Optional[int] = None,
    ) -> Dict[str, Any]:
        """解析文件

        Args:
            sheet_name: Excel sheet 名称
            sheet_index: Excel sheet 索引（从 0 开始）
            encoding: CSV 编码
            delimiter: CSV 分隔符
            limit: 返回行数限制
            offset: 跳过行数
            header_row: 表头行索引（0-based），None 表示使用 pandas 默认行为
            data_start_row: 数据起始行索引（0-based），None 表示表头紧邻数据（header_row+1）；
                三行表头（字段名+类型+中文注释）时必须传真实数据起始行，否则从类型行读值。

        Returns:
            解析结果，包含 columns, rows, total_count 等
        """
        self._file_type = self._detect_file_type()

        if self._file_type == "unknown":
            raise ValueError("Unsupported file type")

        # 计算 pandas 需要读取的行数：offset + limit（如果指定了 limit）
        # 这样可以避免读取整个大文件到内存
        nrows_for_pandas = None
        if limit is not None:
            nrows_for_pandas = offset + limit

        df = self._load_dataframe(sheet_name, sheet_index, encoding, delimiter, nrows=nrows_for_pandas)

        if df is None:
            return {
                "columns": [],
                "rows": [],
                "total_count": 0,
            }

        # 需要重新处理列名和数据：header_row>0（非默认表头），或显式 data_start_row
        # 落在表头之后（三行表头跳过类型行/注释行）。header_row=0 但 data_start_row>1 时
        # pandas 默认 header 读法会从「类型行」开始，也必须重新加载。
        effective_data_start = (
            data_start_row if data_start_row is not None else (header_row + 1 if header_row is not None else None)
        )
        needs_reload = header_row is not None and (
            header_row > 0
            or (effective_data_start is not None and effective_data_start > header_row + 1)
        )
        if needs_reload:
            # pandas 默认用第 0 行作为 header，需要重新加载
            # 将原始 header 行放回数据，然后用指定行作为新 header
            # 重新加载为无 header 模式
            self._df = None  # 清除缓存
            if self.file_path:
                if self._file_type == "excel":
                    # Only the header row and requested preview rows are needed
                    # here.  Reading the full sheet defeats the bounded preview
                    # path for large workbooks with a non-zero header row.
                    raw_nrows = (
                        (effective_data_start or (header_row + 1)) + offset + limit
                        if limit is not None
                        else None
                    )
                    raw_df = self._get_excel_file().parse(
                        sheet_name=sheet_name or sheet_index,
                        header=None,
                        nrows=raw_nrows or None,
                    )
                else:
                    raw_nrows = (
                        (effective_data_start or (header_row + 1)) + offset + limit
                        if limit is not None
                        else None
                    )
                    raw_df = pd.read_csv(
                        self.file_path, encoding=encoding,
                        delimiter=delimiter, header=None,
                        nrows=raw_nrows or None,
                    )
            else:
                raw_df = df  # fallback

            if header_row < len(raw_df):
                new_columns = [
                    str(v).strip() if v is not None and not pd.isna(v) else f"column_{i+1}"
                    for i, v in enumerate(raw_df.iloc[header_row].tolist())
                ]
                df = raw_df.iloc[effective_data_start:].copy().reset_index(drop=True)
                df.columns = new_columns
            self._df = df
        
        # Apply offset and limit
        df_slice = df.iloc[offset:offset + limit] if limit else df.iloc[offset:]

        # Convert to records
        rows = df_slice.to_dict("records")

        # Convert datetime to ISO format
        for row in rows:
            for key, value in row.items():
                if isinstance(value, (pd.Timestamp, datetime)):
                    row[key] = value.isoformat()
                elif pd.isna(value):
                    row[key] = None

        return {
            "columns": list(df.columns),
            "rows": rows,
            "total_count": len(df),
            "sampled_count": len(rows),
            "file_type": self._file_type,
        }

    def get_schema(self) -> Dict[str, Any]:
        """获取表结构"""
        df = self._load_dataframe()

        if df is None:
            return {
                "table_name": "excel_data",
                "comment": "",
                "columns": [],
                "row_count": 0,
            }

        columns = []
        seen_names: Dict[str, int] = {}
        for index, col in enumerate(df.columns):
            # **位置取列**：Excel 导出里表头重名很常见（真机 `dds_zd_fault` 第 1 行既有真表头
            # 又粘了 27 列数据值：`<null>`×6、日期×2、`0`/`200`/大数各×2…），
            # 此时 `df[col]` 返回的是 **DataFrame** 而不是 Series → `df[col].dtype` 直接
            # AttributeError 500（真机复现）。按列序取就不会踩这个坑。
            series = df.iloc[:, index]
            name = _dedupe_column_name(str(col), seen_names)
            dtype = series.dtype
            # 2026-10-15：文件源无法声明 NOT NULL（"本批没空值"≠约束）→ 一律 nullable=True，
            # 否则"推断的 NOT NULL + 后续批次的空值"会把正常行判成必填违规并静默排除。
            nullable = True

            # Map pandas dtype to standard types
            if pd.api.types.is_integer_dtype(dtype):
                col_type = "bigint"
            elif pd.api.types.is_float_dtype(dtype):
                col_type = "double"
            elif pd.api.types.is_bool_dtype(dtype):
                col_type = "boolean"
            elif pd.api.types.is_datetime64_any_dtype(dtype):
                col_type = "timestamp"
            else:
                col_type = "varchar(255)"

            # Get sample values
            non_null = series.dropna().head(5).tolist()

            columns.append({
                "name": name,
                "type": col_type,
                "comment": "",
                "nullable": nullable,
                "primary_key": False,
                "sample_values": non_null,
            })

        return {
            "table_name": os.path.basename(self.file_path) if self.file_path else "excel_data",
            "comment": "",
            "columns": columns,
            "foreign_keys": [],
            "row_count": len(df),
        }

    def get_column_stats(self) -> Dict[str, Dict[str, Any]]:
        """获取列统计信息"""
        df = self._load_dataframe()

        if df is None:
            return {}

        stats = {}
        seen_names: Dict[str, int] = {}
        for index, col in enumerate(df.columns):
            # 同上：位置取列，避免重名列名时 `df[col]` 返回 DataFrame 而炸 `.dtype`；
            # 键也要去重，否则 `<null>` 这类重名列会互相覆盖（真机 dds_zd_fault）
            column_name = _dedupe_column_name(str(col), seen_names)
            col_data = df.iloc[:, index]
            non_null = col_data.dropna()

            # Determine data type category
            dtype = col_data.dtype
            if pd.api.types.is_integer_dtype(dtype):
                type_category = "numeric"
            elif pd.api.types.is_float_dtype(dtype):
                type_category = "numeric"
            elif pd.api.types.is_bool_dtype(dtype):
                type_category = "boolean"
            elif pd.api.types.is_datetime64_any_dtype(dtype):
                type_category = "datetime"
            else:
                type_category = "text"

            # Get unique values for categorical columns
            unique_values = None
            unique_count = col_data.nunique()
            if unique_count <= 20:
                unique_values = non_null.unique().tolist()[:20]

            stats[column_name] = {
                "total_count": len(col_data),
                "null_count": col_data.isna().sum(),
                "null_rate": col_data.isna().sum() / len(col_data) if len(col_data) > 0 else 0,
                "unique_count": unique_count,
                "unique_rate": unique_count / len(non_null) if len(non_null) > 0 else 0,
                "type_category": type_category,
                "unique_values": unique_values,
                "sample_values": non_null.head(10).tolist(),
            }

        return stats

    def get_data_quality_report(self) -> Dict[str, Any]:
        """生成数据质量报告"""
        df = self._load_dataframe()

        if df is None:
            return {"score": 0, "issues": []}

        issues = []
        score = 100

        # Check for empty columns
        for col in df.columns:
            if df[col].isna().all():
                issues.append({
                    "type": "empty_column",
                    "column": col,
                    "severity": "error",
                    "message": f"Column '{col}' is completely empty"
                })
                score -= 10

        # Check for high null rate
        for col in df.columns:
            null_rate = df[col].isna().sum() / len(df)
            if null_rate > 0.5:
                issues.append({
                    "type": "high_null_rate",
                    "column": col,
                    "severity": "warning",
                    "message": f"Column '{col}' has {null_rate*100:.1f}% null values"
                })
                score -= 5

        # Check for duplicate rows
        duplicate_count = df.duplicated().sum()
        if duplicate_count > 0:
            issues.append({
                "type": "duplicate_rows",
                "severity": "warning",
                "message": f"Found {duplicate_count} duplicate rows"
            })
            score -= max(5, int(duplicate_count / len(df) * 100))

        # Check for single-value columns
        for col in df.columns:
            unique_count = df[col].nunique()
            if unique_count == 1:
                issues.append({
                    "type": "single_value_column",
                    "column": col,
                    "severity": "info",
                    "message": f"Column '{col}' has only one unique value"
                })

        return {
            "score": max(0, score),
            "total_rows": len(df),
            "total_columns": len(df.columns),
            "issues": issues,
            "column_stats": self.get_column_stats(),
        }


def parse_file(
    file_path: str = None,
    content: bytes = None,
    **kwargs
) -> Dict[str, Any]:
    """快捷解析函数"""
    with FileParser(file_path=file_path, content=content) as parser:
        return parser.parse(**kwargs)


def get_file_schema(
    file_path: str = None,
    content: bytes = None
) -> Dict[str, Any]:
    """快捷获取文件结构"""
    with FileParser(file_path=file_path, content=content) as parser:
        return parser.get_schema()
