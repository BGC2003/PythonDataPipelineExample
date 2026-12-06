"""Profile step: a summary of every column in the clean data.

Works for any table, so it replaces source-specific reports: type, how many
values are empty or unique, ranges for numbers and dates, and the most common
value for text.
"""
import pandas as pd

PROFILE_COLUMNS = ["column", "type", "rows", "empty", "empty_pct", "unique",
                   "min", "max", "mean", "most_common", "most_common_count"]


def _fmt(value) -> str:
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return ""
    if isinstance(value, pd.Timestamp):
        return value.isoformat(sep=" ").removesuffix(" 00:00:00")
    if isinstance(value, float):
        return f"{value:,.2f}".rstrip("0").rstrip(".")
    return str(value)


def profile(df: pd.DataFrame, types: dict[str, str]) -> pd.DataFrame:
    rows = []
    for col in df.columns:
        s = df[col]
        kind = types.get(col, "str")
        values = s.dropna()
        row = {
            "column": col, "type": kind, "rows": len(s),
            "empty": int(s.isna().sum()),
            "empty_pct": round(100 * s.isna().mean(), 1) if len(s) else 0.0,
            "unique": int(values.nunique()),
            "min": "", "max": "", "mean": "", "most_common": "", "most_common_count": "",
        }
        if not values.empty:
            if kind in ("int", "float"):
                row.update(min=_fmt(float(values.min())), max=_fmt(float(values.max())),
                           mean=_fmt(float(values.mean())))
            elif kind == "date":
                row.update(min=_fmt(values.min()), max=_fmt(values.max()))
            if kind in ("str", "bool", "int"):
                counts = values.astype(str).value_counts()
                row.update(most_common=counts.index[0][:80], most_common_count=str(int(counts.iloc[0])))
        rows.append(row)
    # Everything as text so mixed values display and save cleanly.
    return pd.DataFrame(rows, columns=PROFILE_COLUMNS).astype(str)
