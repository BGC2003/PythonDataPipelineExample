"""Specs: what a source *should* look like, and schema drift detection.

A spec is an optional JSON file. Every key is optional except "type":

{
  "strict": false,              # fail on unexpected new columns?
  "max_reject_rate": 0.5,       # quality gate
  "columns": {
    "order_id":   {"type": "int", "required": true, "unique": true},
    "amount":     {"type": "float", "min": 0, "max": 10000},
    "order_date": {"type": "date", "max": "today"},
    "status":     {"type": "str", "allowed": ["pending", "shipped"]},
    "email":      {"type": "str", "pattern": "email"},
    "notes":      {"type": "str", "optional": true}
  }
}

  required  the value can't be empty          unique    no repeated values
  min/max   numbers, or dates ("today" ok)    allowed   list of permitted values
  pattern   regex, or "email" / "url"         optional  the column may be absent

Without a spec, column types are inferred from the data. Every run saves the
inferred spec as a starting point you can edit and pass back in with --spec.
"""
import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pandas as pd

from . import config
from .parsing import TYPES, failure_rate, infer_type, standardise_name

log = logging.getLogger(__name__)

PATTERNS = {
    "email": r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}",
    "url": r"https?://\S+",
}

TABLE_COLUMNS = ["column", "type", "required", "unique", "min", "max", "allowed", "pattern", "optional"]


class SchemaError(Exception):
    """The source is structurally wrong: missing columns, type drift, no rows."""


@dataclass
class ColumnSpec:
    type: str = "str"
    required: bool = False
    unique: bool = False
    optional: bool = False
    min: float | str | None = None
    max: float | str | None = None
    allowed: list | None = None
    pattern: str | None = None

    def __post_init__(self):
        if self.type not in TYPES:
            raise ValueError(f"Unknown type {self.type!r}; expected one of {TYPES}")


@dataclass
class Spec:
    columns: dict[str, ColumnSpec] = field(default_factory=dict)
    strict: bool = False
    max_reject_rate: float = config.MAX_REJECT_RATE

    # --- JSON ------------------------------------------------------------------
    @classmethod
    def from_dict(cls, data: dict) -> "Spec":
        unknown = set(data) - {"strict", "max_reject_rate", "columns"}
        if unknown:
            raise ValueError(f"Unknown spec keys: {sorted(unknown)}")
        columns = {standardise_name(name): ColumnSpec(**(rules or {}))
                   for name, rules in data.get("columns", {}).items()}
        return cls(columns, bool(data.get("strict", False)),
                   float(data.get("max_reject_rate", config.MAX_REJECT_RATE)))

    def to_dict(self) -> dict:
        def compact(c: ColumnSpec) -> dict:   # leave out unset rules
            # `is` checks so a rule like "min": 0 is kept (0 == False in Python).
            return {k: v for k, v in asdict(c).items()
                    if k == "type" or not (v is None or v is False or v == [])}
        return {"strict": self.strict, "max_reject_rate": self.max_reject_rate,
                "columns": {name: compact(c) for name, c in self.columns.items()}}

    @classmethod
    def load(cls, path: Path) -> "Spec":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2, default=str), encoding="utf-8")
        return path

    # --- Table form (used by the GUI's rules editor) ---------------------------
    def to_table(self) -> pd.DataFrame:
        rows = []
        for name, c in self.columns.items():
            rows.append({
                "column": name, "type": c.type, "required": c.required, "unique": c.unique,
                "min": "" if c.min is None else str(c.min),
                "max": "" if c.max is None else str(c.max),
                "allowed": ", ".join(map(str, c.allowed or [])),
                "pattern": c.pattern or "", "optional": c.optional,
            })
        return pd.DataFrame(rows, columns=TABLE_COLUMNS)

    @classmethod
    def from_table(cls, table: pd.DataFrame, strict: bool = False,
                   max_reject_rate: float = config.MAX_REJECT_RATE) -> "Spec":
        def text(v):
            return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip()

        def bound(v):
            v = text(v)
            if not v:
                return None
            try:
                return float(v)
            except ValueError:
                return v   # a date or "today"

        columns = {}
        for row in table.to_dict("records"):
            name = text(row.get("column"))
            if not name:
                continue
            allowed = [a.strip() for a in text(row.get("allowed")).split(",") if a.strip()]
            columns[standardise_name(name)] = ColumnSpec(
                type=text(row.get("type")) or "str",
                required=bool(row.get("required")), unique=bool(row.get("unique")),
                optional=bool(row.get("optional")),
                min=bound(row.get("min")), max=bound(row.get("max")),
                allowed=allowed or None, pattern=text(row.get("pattern")) or None,
            )
        return cls(columns, strict, max_reject_rate)


def infer_spec(df: pd.DataFrame, threshold: float = config.INFER_THRESHOLD) -> Spec:
    """A spec with each column's inferred type and no rules."""
    return Spec(columns={col: ColumnSpec(type=infer_type(df[col], threshold)) for col in df.columns})


def check_drift(df: pd.DataFrame, spec: Spec, strict: bool | None = None,
                type_drift_threshold: float = config.TYPE_DRIFT_THRESHOLD) -> dict:
    """Compare a source with its spec. Returns a drift report, or raises
    SchemaError if the drift is serious enough that the run can't be trusted."""
    strict = spec.strict if strict is None else strict
    columns = set(df.columns)
    missing = [c for c, cs in spec.columns.items() if c not in columns and not cs.optional]
    unexpected = sorted(columns - set(spec.columns))

    type_drift = {}
    for col, cs in spec.columns.items():
        if col in columns:
            rate = failure_rate(df[col], cs.type)
            if rate > type_drift_threshold:
                type_drift[col] = f"expected {cs.type}, {rate:.0%} of values don't match"

    if unexpected:
        log.warning("Unexpected columns (schema drift): %s", unexpected)

    problems = []
    if missing:
        problems.append(f"missing columns {missing}")
    if type_drift:
        problems.append(f"type drift {type_drift}")
    if strict and unexpected:
        problems.append(f"unexpected columns {unexpected} (strict mode)")
    if problems:
        raise SchemaError("; ".join(problems))
    return {"missing_columns": missing, "unexpected_columns": unexpected, "type_drift": type_drift}
