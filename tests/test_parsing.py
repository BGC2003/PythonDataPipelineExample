"""Type inference and conversion."""
import numpy as np
import pandas as pd
import pytest

from pipeline.parsing import convert, failure_rate, infer_type, standardise_name


def s(*values):
    return pd.Series(values, dtype=object)


@pytest.mark.parametrize("values, expected", [
    (["1", "2", "3"], "int"),
    (["1,000", "$7", "  42 "], "int"),
    (["1.5", "$1,250.50", "£9.99"], "float"),
    (["2026-01-15", "01/20/2026", "2026/02/03"], "date"),
    (["15 Jan 2026", "January 16, 2026"], "date"),
    (["yes", "No", "TRUE", "f"], "bool"),
    (["Leeds", "York"], "str"),
    (["007", "012", "123"], "str"),                    # leading zeros: a code, not a number
    (["1-770-736-8031", "010-692-6593"], "str"),       # phone numbers aren't dates
    (["+44 7700 900123", "+44 7700 900456"], "str"),   # ...or numbers
    (["1", "2", "3", "4", "oops"], "int"),             # 80% is enough
    (["1", "2", "x", "y"], "str"),                     # 50% is not
    ([], "str"),
])
def test_infer_type_from_text(values, expected):
    assert infer_type(s(*values)) == expected


def test_infer_type_from_api_values():
    assert infer_type(pd.Series([1, 2, 3])) == "int"
    assert infer_type(pd.Series([1.0, 2.0, np.nan])) == "int"
    assert infer_type(pd.Series([1.5, 2.0])) == "float"
    assert infer_type(pd.Series([True, False])) == "bool"


def test_convert_int_rejects_decimals_and_junk():
    out = convert(s("1", "2.5", "x", None), "int")
    assert out.tolist()[:1] == [1] and out.iloc[1:].isna().all()


def test_convert_float_strips_currency():
    assert convert(s("$1,250.50", "£3"), "float").tolist() == [1250.5, 3.0]


def test_convert_date_mixed_formats_and_timezones():
    out = convert(s("2026-01-15", "01/20/2026", "2026-03-01T10:00:00+01:00", "nope"), "date")
    assert out.iloc[0] == pd.Timestamp("2026-01-15")
    assert out.iloc[1] == pd.Timestamp("2026-01-20")
    assert out.iloc[2] == pd.Timestamp("2026-03-01 09:00")   # stored as UTC
    assert pd.isna(out.iloc[3])


def test_convert_bool():
    assert convert(s("yes", "N", "1", "maybe"), "bool").tolist() == [True, False, True, pd.NA]


def test_failure_rate():
    assert failure_rate(s("1", "2", "x", None), "int") == pytest.approx(1 / 3)
    assert failure_rate(s("anything"), "str") == 0.0


@pytest.mark.parametrize("raw, clean", [
    (" Order ID ", "order_id"), ("address.city", "address_city"), ("£ Amount (GBP)", "amount_gbp"), ("!!!", "column"),
])
def test_standardise_name(raw, clean):
    assert standardise_name(raw) == clean
