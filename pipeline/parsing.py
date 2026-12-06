"""Low-level helpers: column names, null tokens, type inference and type conversion.

Supported column types:
    int    whole numbers           "42", "1,000", "$7"
    float  decimal numbers         "3.14", "$1,250.50", "£9.99"
    date   dates / datetimes       "2026-01-15", "01/20/2026", "2026/02/03 14:00"
    bool   true/false              "yes", "No", "TRUE", "f"
    str    anything else (text)
"""
import re

import numpy as np
import pandas as pd

TYPES = ("int", "float", "date", "bool", "str")

# Strings that really mean "no value".
NULL_TOKENS = {"", "na", "n/a", "null", "none", "nan", "-", "?", "#n/a"}

TRUE_WORDS = {"true", "yes", "y", "t"}
FALSE_WORDS = {"false", "no", "n", "f"}
CURRENCY_AND_SEPARATORS = r"[$£€¥,\s]"

# Only values that look like dates are tried as dates, so that things like
# phone numbers or postcodes are never mistaken for them.
DATE_LIKE = re.compile(
    r"^(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}"            # 2026-01-15, 2026/1/5
    r"|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}"           # 01/20/2026, 5.1.26
    r"|\d{1,2}\s+[A-Za-z]{3,}\.?,?\s+\d{2,4}"     # 15 Jan 2026
    r"|[A-Za-z]{3,}\.?\s+\d{1,2},?\s+\d{2,4})"    # January 15, 2026
)


# --- Names and nulls -----------------------------------------------------------

def standardise_name(name) -> str:
    """' Order ID ' -> 'order_id', 'address.city' -> 'address_city'."""
    return re.sub(r"[^0-9a-z]+", "_", str(name).strip().lower()).strip("_") or "column"


def is_null_token(value) -> bool:
    return isinstance(value, str) and value.strip().lower() in NULL_TOKENS


# --- Conversion ------------------------------------------------------------------

def to_number(series: pd.Series) -> pd.Series:
    stripped = series.map(
        lambda v: re.sub(CURRENCY_AND_SEPARATORS, "", v) if isinstance(v, str) else v
    )
    return pd.to_numeric(stripped, errors="coerce")


def to_date(series: pd.Series) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(series):
        return series
    text = series.where(series.map(lambda v: isinstance(v, str)), np.nan)
    parsed = pd.to_datetime(text, errors="coerce", format="mixed", utc=True)
    return parsed.dt.tz_localize(None)   # store as plain UTC timestamps


def to_bool(series: pd.Series) -> pd.Series:
    def convert(v):
        if isinstance(v, (bool, np.bool_)):
            return bool(v)
        word = str(v).strip().lower()
        if word in TRUE_WORDS or word == "1":
            return True
        if word in FALSE_WORDS or word == "0":
            return False
        return pd.NA
    return series.map(convert, na_action="ignore").astype("boolean")


def convert(series: pd.Series, kind: str) -> pd.Series:
    """Convert a column to `kind`. Values that can't be converted become empty."""
    if kind not in TYPES:
        raise ValueError(f"Unknown type {kind!r}; expected one of {TYPES}")
    if kind == "int":
        nums = to_number(series)
        return nums.where(nums % 1 == 0).astype("Int64")
    if kind == "float":
        return to_number(series).astype("float64")
    if kind == "date":
        return to_date(series)
    if kind == "bool":
        return to_bool(series)
    return series.map(lambda v: v if isinstance(v, str) else str(v), na_action="ignore")


def failure_rate(series: pd.Series, kind: str) -> float:
    """Share of non-empty values that don't convert to `kind` (0.0 to 1.0)."""
    values = series.dropna()
    if kind == "str" or values.empty:
        return 0.0
    return float(convert(values, kind).isna().mean())


# --- Inference -------------------------------------------------------------------

def infer_type(series: pd.Series, threshold: float = 0.8) -> str:
    """Guess a column's type from its values."""
    values = series.dropna()
    if values.empty:
        return "str"
    if pd.api.types.is_bool_dtype(values):
        return "bool"
    if pd.api.types.is_integer_dtype(values):
        return "int"
    if pd.api.types.is_float_dtype(values):
        return "int" if (values % 1 == 0).all() else "float"
    if pd.api.types.is_datetime64_any_dtype(values):
        return "date"

    text = values.astype(str).str.strip()
    if text.str.lower().isin(TRUE_WORDS | FALSE_WORDS).mean() >= threshold:
        return "bool"

    nums = to_number(text)
    if nums.notna().mean() >= threshold:
        # Leading zeros (007, postcodes) or a leading + (phone numbers): codes, not numbers.
        if text.str.match(r"^(0\d|\+)").any():
            return "str"
        return "int" if (nums.dropna() % 1 == 0).all() else "float"

    looks_like_date = text.map(lambda v: bool(DATE_LIKE.match(v)))
    if looks_like_date.mean() >= threshold:
        if to_date(text).notna().mean() >= threshold:
            return "date"
    return "str"
