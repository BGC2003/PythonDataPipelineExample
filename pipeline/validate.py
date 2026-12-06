"""Validate step: row-level rules and a quality gate.

Rules come from two places:
  - every typed column: values that didn't match the type   (always on)
  - the spec, if given: required, unique, min/max, allowed, pattern

Rows that break a rule are not silently dropped: they are split into a
"rejected" (quarantine) table listing every rule they broke.
"""
import logging
from dataclasses import dataclass, field
from typing import Callable

import pandas as pd

from .schema import PATTERNS, Spec

log = logging.getLogger(__name__)

# A rule is (name, check). The check returns True for rows that PASS.
Rule = tuple[str, Callable[[pd.DataFrame], pd.Series]]

TYPE_WORDS = {"int": "whole_number", "float": "number", "date": "date", "bool": "true_false"}


class DataQualityError(Exception):
    """Too many rows failed validation for the output to be trusted."""


@dataclass
class ValidationResult:
    valid: pd.DataFrame
    rejected: pd.DataFrame
    failures: dict[str, int] = field(default_factory=dict)

    @property
    def reject_rate(self) -> float:
        total = len(self.valid) + len(self.rejected)
        return len(self.rejected) / total if total else 0.0


def _bound(value, kind: str):
    """Turn a spec's min/max into something comparable with the column."""
    if kind == "date":
        if str(value).lower() == "today":
            return pd.Timestamp.now().normalize() + pd.Timedelta(days=1) - pd.Timedelta(microseconds=1)
        return pd.Timestamp(value)
    return float(value)


def build_rules(df: pd.DataFrame, types: dict[str, str], invalid: pd.DataFrame, spec: Spec | None) -> list[Rule]:
    rules: list[Rule] = []

    # 1. Type checks, for every typed column.
    for col, kind in types.items():
        if kind != "str" and col in invalid.columns and invalid[col].any():
            rules.append((f"{col}_not_{TYPE_WORDS[kind]}", lambda d, m=invalid[col]: ~m))

    # 2. Rules from the spec.
    for col, cs in (spec.columns.items() if spec else []):
        if col not in df.columns:
            continue
        kind = types.get(col, cs.type)
        if cs.required:
            # Values that failed type conversion are reported by the type check, not here too.
            rules.append((f"{col}_missing", lambda d, c=col, m=invalid[col]: d[c].notna() | m))
        if cs.unique:
            rules.append((f"{col}_duplicate", lambda d, c=col: d[c].isna() | ~d[c].duplicated()))
        for edge, op in (("min", "ge"), ("max", "le")):
            limit = getattr(cs, edge)
            if limit is None:
                continue
            if kind not in ("int", "float", "date"):
                log.warning("Ignoring %s on '%s': only works on numbers and dates", edge, col)
                continue
            name = f"{col}_{'below_min' if edge == 'min' else 'above_max'}"
            if kind == "date" and str(limit).lower() == "today" and edge == "max":
                name = f"{col}_in_future"
            bound = _bound(limit, kind)
            rules.append((name, lambda d, c=col, b=bound, o=op: d[c].isna() | getattr(d[c], o)(b)))
        if cs.allowed:
            allowed = {str(a).strip().lower() for a in cs.allowed}
            rules.append((f"{col}_not_allowed",
                          lambda d, c=col, a=allowed: d[c].isna() | d[c].astype(str).str.strip().str.lower().isin(a)))
        if cs.pattern:
            regex = PATTERNS.get(cs.pattern, cs.pattern)
            word = cs.pattern if cs.pattern in PATTERNS else "pattern"
            rules.append((f"{col}_bad_{word}",
                          lambda d, c=col, r=regex: d[c].isna() | d[c].astype(str).str.fullmatch(r)))
    return rules


def run_rules(df: pd.DataFrame, rules: list[Rule]) -> ValidationResult:
    flags = pd.DataFrame(index=df.index)
    for rule_name, check in rules:
        passed = check(df).fillna(False).astype(bool)
        flags[rule_name] = ~passed

    reasons = pd.Series("", index=df.index, dtype=object)
    for rule_name in flags.columns:
        reasons = reasons.where(~flags[rule_name], reasons + rule_name + "; ")
    reasons = reasons.str.rstrip("; ")

    bad = flags.any(axis=1) if len(flags.columns) else pd.Series(False, index=df.index)
    result = ValidationResult(
        valid=df[~bad].reset_index(drop=True),
        rejected=df[bad].assign(rejection_reason=reasons[bad]).reset_index(drop=True),
        failures={k: int(v) for k, v in flags.sum().items() if v},
    )
    log.info("Validated: %d valid, %d rejected %s",
             len(result.valid), len(result.rejected), result.failures or "")
    return result


def enforce_quality_gate(result: ValidationResult, max_reject_rate: float) -> None:
    if result.reject_rate > max_reject_rate:
        raise DataQualityError(
            f"{result.reject_rate:.0%} of rows rejected (limit {max_reject_rate:.0%}). "
            f"Failures: {result.failures}"
        )
