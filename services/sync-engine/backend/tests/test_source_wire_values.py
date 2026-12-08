"""Typed source values remain exact through both directions of the internal wire."""
from decimal import Decimal

import pytest

from app.sources.wire_values import decode_wire_value, encode_wire_value


def test_source_values_round_trip_exact_nested_numbers_arrays_and_binary():
    value = {"a/b~": [Decimal("9007199254740993.01"), {"blob": b"\xff\x00"}], "flag": False, "zero": 0}
    encoded, types = encode_wire_value(value)
    assert encoded["a/b~"][0] == "9007199254740993.01"
    assert types["/a~1b~0/0"] == "decimal"
    assert decode_wire_value(encoded, types) == value


@pytest.mark.parametrize("value", [float("nan"), float("inf"), Decimal("NaN")])
def test_non_finite_values_are_errors_not_null(value):
    with pytest.raises(ValueError, match="source_non_finite_value"):
        encode_wire_value({"amount": value})


def test_wire_type_metadata_must_reference_an_existing_value():
    with pytest.raises(ValueError, match="source_wire_path_missing"):
        decode_wire_value({"amount": "1"}, {"/missing": "decimal"})
