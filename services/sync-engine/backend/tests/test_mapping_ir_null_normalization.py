from app.pipeline.mapping_ir import (
    _cast_value,
    _format_date,
    _normalize_null,
    _normalize_target_null,
)


def test_null_sentinels_are_missing_for_typed_targets():
    assert _format_date("\\N", {}, target_type="date") is None
    assert _format_date("N/A", {}, target_type="date") is None
    assert _format_date("0", {}, target_type="date") is None
    assert _format_date("0000-00-00", {}, target_type="date") is None
    assert _cast_value("\\N", {"target_type": "decimal"}) is None
    assert _cast_value("\\N", {"target_type": "integer"}) is None
    assert _cast_value("N/A", {"target_type": "decimal"}) is None
    assert _normalize_target_null("\\N", "date") is None
    assert _normalize_target_null("0", "date") is None


def test_null_normalization_does_not_swallow_legitimate_values():
    assert _format_date("2025-12-20", {}, target_type="date") == "2025-12-20"
    assert _cast_value("0", {"target_type": "integer"}) == 0
    assert _normalize_target_null("0", "integer") == "0"
    assert _normalize_target_null("\\N", "varchar") == "\\N"


def test_date_target_ignores_model_output_time_format():
    """date 目标必须产出 date，而不是模型配置的 datetime 文本。"""

    assert _format_date(
        "2025-12-20 00:00:00",
        {"input_format": "YYYY-MM-DD HH:mm:ss", "output_format": "YYYY-MM-DD HH:mm:ss"},
        target_type="date",
    ) == "2025-12-20"


def test_null_normalize_defaults_include_export_sentinels():
    assert _normalize_null("\\N", {}) is None
    assert _normalize_null("N/A", {}) is None
    assert _normalize_null("待定", {}) == "待定"
