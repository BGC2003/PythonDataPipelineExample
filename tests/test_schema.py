"""Specs and schema drift detection."""
import pandas as pd
import pytest

from pipeline.schema import ColumnSpec, SchemaError, Spec, check_drift, infer_spec

SPEC = Spec(columns={
    "order_id": ColumnSpec(type="int", required=True, unique=True),
    "amount": ColumnSpec(type="float", min=0),
    "order_date": ColumnSpec(type="date"),
    "notes": ColumnSpec(type="str", optional=True),
})


def data(**extra):
    df = pd.DataFrame({
        "order_id": ["1", "2", "3"],
        "amount": ["$10.00", "20", "1,250.50"],
        "order_date": ["2026-01-01", "01/02/2026", "2026/03/01"],
    }, dtype=object)
    return df.assign(**extra)


def test_no_drift():
    assert check_drift(data(), SPEC) == {"missing_columns": [], "unexpected_columns": [], "type_drift": {}}


def test_missing_column_raises():
    with pytest.raises(SchemaError, match=r"missing columns \['amount'\]"):
        check_drift(data().drop(columns="amount"), SPEC)


def test_optional_column_may_be_absent_or_present():
    check_drift(data(), SPEC)
    check_drift(data(notes=["a", "b", "c"]), SPEC)


def test_unexpected_column_warns_or_fails_in_strict_mode():
    assert check_drift(data(coupon=["x", "y", "z"]), SPEC)["unexpected_columns"] == ["coupon"]
    with pytest.raises(SchemaError, match="strict"):
        check_drift(data(coupon=["x", "y", "z"]), SPEC, strict=True)


def test_spec_strict_setting_is_used():
    strict_spec = Spec(columns=SPEC.columns, strict=True)
    with pytest.raises(SchemaError):
        check_drift(data(coupon=["x", "y", "z"]), strict_spec)


def test_type_drift_raises():
    with pytest.raises(SchemaError, match="type drift.*amount"):
        check_drift(data(amount=["ten", "twenty", "30"]), SPEC)


def test_a_few_bad_values_are_not_drift():
    assert check_drift(data(order_date=["2026-01-01", "nope", "2026-03-01"]), SPEC)["type_drift"] == {}


def test_infer_spec():
    spec = infer_spec(data())
    assert {c: cs.type for c, cs in spec.columns.items()} == {
        "order_id": "int", "amount": "float", "order_date": "date"}


def test_json_round_trip(tmp_path):
    path = SPEC.save(tmp_path / "spec.json")
    assert Spec.load(path) == SPEC
    assert '"min": 0' in path.read_text()   # a zero rule isn't dropped


def test_spec_column_names_are_tidied():
    spec = Spec.from_dict({"columns": {" Order ID ": {"type": "int"}}})
    assert list(spec.columns) == ["order_id"]


def test_bad_spec_is_rejected():
    with pytest.raises(ValueError, match="Unknown type"):
        Spec.from_dict({"columns": {"a": {"type": "number"}}})
    with pytest.raises(ValueError, match="Unknown spec keys"):
        Spec.from_dict({"colums": {}})
    with pytest.raises(TypeError):
        Spec.from_dict({"columns": {"a": {"type": "int", "requred": True}}})


def test_table_round_trip():
    spec = Spec(columns={
        "status": ColumnSpec(type="str", allowed=["a", "b"], pattern="email"),
        "when": ColumnSpec(type="date", max="today", required=True),
        "amount": ColumnSpec(type="float", min=0.0, max=99.5),
    }, strict=True, max_reject_rate=0.25)
    back = Spec.from_table(spec.to_table(), strict=True, max_reject_rate=0.25)
    assert back == spec
