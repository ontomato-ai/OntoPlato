from __future__ import annotations

import json
from datetime import date, datetime

import pytest

from app.m3_incremental import (
    M3ValueError,
    m3_strict_literal,
    normalize_m3_scalar,
)
from app.migrations import MIGRATIONS


@pytest.mark.parametrize(
    ("raw_type", "value", "expected"),
    [
        ("varchar", "", ""),
        ("text", {"业务": "售后", "等级": 2}, '{"业务":"售后","等级":2}'),
        ("int", "2147483647", 2147483647),
        ("bigint", "9223372036854775807", 9223372036854775807),
        ("double", "42.50", 42.5),
        ("float", 3.25, 3.25),
        ("boolean", "是", True),
        ("boolean", "false", False),
        ("date", date(2026, 7, 16), "2026-07-16"),
        ("timestamp", datetime(2026, 7, 16, 9, 30, 45), "2026-07-16 09:30:45"),
        ("varchar", None, None),
    ],
)
def test_normalize_m3_scalar_accepts_proven_scalar_contract(raw_type, value, expected):
    assert normalize_m3_scalar(value, raw_type) == expected


@pytest.mark.parametrize(
    ("raw_type", "value", "code"),
    [
        ("boolean", "也许", "invalid_boolean"),
        ("int", "12.8", "invalid_integer"),
        ("int", "2147483648", "integer_out_of_range"),
        ("bigint", "9223372036854775808", "integer_out_of_range"),
        ("double", "NaN", "non_finite_number"),
        ("float", "Infinity", "non_finite_number"),
        ("date", "2026-02-30", "invalid_date"),
        ("timestamp", "not-a-time", "invalid_timestamp"),
        ("map", {"a": 1}, "unsupported_m3_type"),
        ("list<varchar>", ["a"], "unsupported_m3_type"),
    ],
)
def test_normalize_m3_scalar_rejects_values_m3_would_coerce_or_cannot_store(raw_type, value, code):
    with pytest.raises(M3ValueError) as exc_info:
        normalize_m3_scalar(value, raw_type)

    assert exc_info.value.code == code


def test_strict_literal_preserves_empty_text_and_distinguishes_null():
    assert m3_strict_literal("", "varchar") == "''"
    assert m3_strict_literal(None, "varchar") == "NULL"
    assert m3_strict_literal("O'Reilly\\华北", "text") == "'O''Reilly\\华北'"














def test_postgresql_migration_declares_incremental_state_without_source_row_payloads():
    schema = "\n".join(
        statement
        for migration in MIGRATIONS
        for statement in migration.statements
    ).lower()

    assert "create table m3_class_sync_state" in schema
    assert "create table m3_object_sync_state" in schema
    assert "create table m3_relation_sync_state" in schema
    assert "create table m3_sync_failures" in schema
    assert "identity_signature text" in schema
    assert "identity_rule jsonb" in schema
    object_table = schema.split("create table m3_object_sync_state", 1)[1].split(")", 1)[0]
    assert "row_hash" in object_table
    assert "field_hashes" in object_table
    assert "source_row" not in object_table
    assert "row_values" not in object_table
















