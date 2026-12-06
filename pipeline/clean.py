"""Clean step: tidy names and text, convert types, drop empty and duplicate rows.

Values that can't be converted to their column's type are emptied, and recorded
in an `invalid` mask so validation can reject those rows with a clear reason.
"""
import logging

import numpy as np
import pandas as pd

from .parsing import convert, is_null_token, standardise_name

log = logging.getLogger(__name__)


def standardise_columns(df: pd.DataFrame) -> pd.DataFrame:
    """snake_case column names, made unique ('name', 'name_2') if they collide."""
    seen: dict[str, int] = {}
    names = []
    for col in df.columns:
        name = standardise_name(col)
        seen[name] = seen.get(name, 0) + 1
        names.append(name if seen[name] == 1 else f"{name}_{seen[name]}")
    df = df.copy()
    df.columns = names
    return df


def normalise_strings(df: pd.DataFrame) -> pd.DataFrame:
    """Trim whitespace in text columns and turn null-like tokens ('N/A', '') into NaN."""
    df = df.copy()
    for col in df.columns:
        if pd.api.types.is_object_dtype(df[col]) or pd.api.types.is_string_dtype(df[col]):
            stripped = df[col].map(lambda v: v.strip() if isinstance(v, str) else v)
            df[col] = stripped.where(~stripped.map(is_null_token), np.nan)
    return df


def tidy(df: pd.DataFrame) -> pd.DataFrame:
    """Names and text only; no type changes. Used before schema checks."""
    return normalise_strings(standardise_columns(df))


def cast_columns(df: pd.DataFrame, types: dict[str, str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Convert each column to its type. Returns (typed data, invalid mask)."""
    typed = df.copy()
    invalid = pd.DataFrame(False, index=df.index, columns=df.columns)
    for col, kind in types.items():
        if col in df.columns:
            typed[col] = convert(df[col], kind)
            invalid[col] = df[col].notna() & typed[col].isna()
    return typed, invalid


def clean(df: pd.DataFrame, types: dict[str, str]) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Expects tidied data. Returns (clean data, invalid mask, stats)."""
    before = len(df)
    df = df.dropna(how="all")
    empty = before - len(df)

    typed, invalid = cast_columns(df, types)
    # Dedupe *after* typing so "$85" and "85.00" count as the same value.
    keep = ~typed.duplicated()
    typed, invalid = typed[keep].reset_index(drop=True), invalid[keep].reset_index(drop=True)

    stats = {
        "empty_rows_dropped": int(empty),
        "duplicate_rows_dropped": int((~keep).sum()),
        "values_not_matching_type": {c: int(n) for c, n in invalid.sum().items() if n},
    }
    log.info("Cleaned: %d rows (%s)", len(typed), stats)
    return typed, invalid, stats
