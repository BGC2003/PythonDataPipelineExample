"""Cleaning, every rule type, rejection reasons and the quality gate."""
import pandas as pd
import pytest

from pipeline.clean import clean, standardise_columns, tidy
from pipeline.schema import ColumnSpec, Spec
from pipeline.validate import (
    DataQualityError,
    ValidationResult,
    build_rules,
    enforce_quality_gate,
    run_rules,
)


def validate(rows: dict, spec: Spec | None, types: dict):
    df = tidy(pd.DataFrame(rows, dtype=object))
    cleaned, invalid, stats = clean(df, types)
    return run_rules(cleaned, build_rules(cleaned, types, invalid, spec)), stats


def reasons(result, key):
    return result.rejected.set_index(key)["rejection_reason"].to_dict()


def test_tidy_names_and_null_tokens():
    df = tidy(pd.DataFrame({" First Name ": ["  Ada ", "N/A", "", "null"]}, dtype=object))
    assert list(df.columns) == ["first_name"]
    assert df["first_name"][0] == "Ada" and df["first_name"][1:].isna().all()


def test_duplicate_column_names_are_made_unique():
    df = pd.DataFrame([[1, 2]], columns=["Name", "name "])
    assert list(standardise_columns(df).columns) == ["name", "name_2"]


def test_clean_drops_empty_rows_and_duplicates_after_typing():
    result, stats = validate({"id": ["1", "1", None], "amount": ["$85", "85.00", None]}, None,
                             {"id": "int", "amount": "float"})
    assert stats["empty_rows_dropped"] == 1 and stats["duplicate_rows_dropped"] == 1
    assert len(result.valid) == 1


def test_type_checks_run_without_a_spec():
    result, stats = validate({"id": ["1", "2", "x"]}, None, {"id": "int"})
    assert stats["values_not_matching_type"] == {"id": 1}
    assert result.rejected["rejection_reason"].tolist() == ["id_not_whole_number"]


def test_every_spec_rule():
    spec = Spec(columns={
        "id": ColumnSpec(type="int", required=True, unique=True),
        "amount": ColumnSpec(type="float", min=0, max=100),
        "day": ColumnSpec(type="date", max="today"),
        "status": ColumnSpec(type="str", allowed=["open", "closed"]),
        "email": ColumnSpec(type="str", pattern="email"),
        "code": ColumnSpec(type="str", pattern=r"[A-Z]{3}-\d+"),
    })
    types = {c: cs.type for c, cs in spec.columns.items()}
    rows = {
        "id":     ["1", "2", "2", None, "5", "6", "7", "8", "9"],
        "amount": ["50", "50", "50", "50", "-1", "500", "50", "50", "50"],
        "day":    ["2026-01-01"] * 6 + ["2999-01-01", "2026-01-01", "2026-01-01"],
        "status": ["OPEN", "open", "open", "open", "open", "open", "open", "maybe", "open"],
        "email":  ["a@b.com"] * 8 + ["not-an-email"],
        "code":   ["ABC-1", "ABC-2", "ABC-3", "ABC-4", "ABC-5", "ABC-6", "ABC-7", "ABC-8", "abc"],
    }
    result, _ = validate(rows, spec, types)
    assert result.valid["id"].tolist() == [1, 2]          # "OPEN" passes: allowed isn't case-sensitive
    got = result.rejected["rejection_reason"].tolist()
    assert got == [
        "id_duplicate",
        "id_missing",
        "amount_below_min",
        "amount_above_max",
        "day_in_future",
        "status_not_allowed",
        "email_bad_email; code_bad_pattern",
    ]


def test_unparseable_required_value_reports_type_not_missing():
    spec = Spec(columns={"id": ColumnSpec(type="int", required=True)})
    result, _ = validate({"id": ["1", "x"]}, spec, {"id": "int"})
    assert result.rejected["rejection_reason"].tolist() == ["id_not_whole_number"]


def test_min_max_on_text_is_ignored():
    spec = Spec(columns={"name": ColumnSpec(type="str", min=1)})
    result, _ = validate({"name": ["a", "b"]}, spec, {"name": "str"})
    assert len(result.valid) == 2


def test_quality_gate():
    result = ValidationResult(valid=pd.DataFrame(index=range(1)), rejected=pd.DataFrame(index=range(3)))
    with pytest.raises(DataQualityError):
        enforce_quality_gate(result, 0.5)
    enforce_quality_gate(result, 0.8)
