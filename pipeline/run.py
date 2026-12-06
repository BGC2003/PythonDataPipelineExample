"""Pipeline entry point and CLI.

    extract -> tidy -> schema drift -> clean (types) -> validate -> profile -> load

    python -m pipeline examples/csv/orders.csv
    python -m pipeline examples/csv/orders.csv --spec examples/specs/orders_spec.json
    python -m pipeline https://jsonplaceholder.typicode.com/users
    python -m pipeline https://api.example.com/items --header "Authorization: Bearer $API_TOKEN"
    python -m pipeline --help

Exit codes (so schedulers and CI can tell failures apart):
    0 success | 3 source missing/unreadable | 4 schema drift | 5 data-quality gate failed
"""
import argparse
import json
import logging
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

from . import config
from .clean import clean, tidy
from .extract import extract, source_name
from .load import save_csv, save_report, save_sqlite
from .parsing import standardise_name
from .profile import profile
from .schema import SchemaError, Spec, check_drift, infer_spec
from .validate import DataQualityError, build_rules, enforce_quality_gate, run_rules

log = logging.getLogger("pipeline")

EXIT_OK, EXIT_SOURCE, EXIT_SCHEMA, EXIT_QUALITY = 0, 3, 4, 5


@dataclass
class PipelineResult:
    clean: pd.DataFrame        # rows that passed every check
    rejected: pd.DataFrame     # rows that failed, with a rejection_reason column
    profile: pd.DataFrame      # one row per column
    inferred_spec: Spec        # types guessed from the data (a starting point for a spec)
    report: dict


def process(raw: pd.DataFrame, name: str, spec: Spec | None = None,
            output_dir: Path | None = None, strict: bool | None = None,
            source_label: str = "") -> PipelineResult:
    """Run every step after extract on an already-loaded table."""
    started = datetime.now()
    name = standardise_name(name)

    # Tidy names and text, then check the shape before touching types.
    df = tidy(raw)
    if df.empty or df.dropna(how="all").empty:
        raise SchemaError("source has no rows")
    inferred = infer_spec(df)
    drift = check_drift(df, spec, strict, config.TYPE_DRIFT_THRESHOLD) if spec else None

    # Spec types win; anything the spec doesn't mention uses the inferred type.
    types = {col: (spec.columns[col].type if spec and col in spec.columns else inferred.columns[col].type)
             for col in df.columns}

    cleaned, invalid, clean_stats = clean(df, types)
    result = run_rules(cleaned, build_rules(cleaned, types, invalid, spec))
    enforce_quality_gate(result, spec.max_reject_rate if spec else config.MAX_REJECT_RATE)

    col_profile = profile(result.valid, types)

    report = {
        "source": source_label or name,
        "name": name,
        "started_at": started.isoformat(timespec="seconds"),
        "duration_seconds": round((datetime.now() - started).total_seconds(), 2),
        "spec_used": spec is not None,
        "column_types": types,
        "schema_drift": drift,
        "rows": {
            "in": len(raw),
            "empty_dropped": clean_stats["empty_rows_dropped"],
            "duplicates_dropped": clean_stats["duplicate_rows_dropped"],
            "valid": len(result.valid),
            "rejected": len(result.rejected),
        },
        "values_not_matching_type": clean_stats["values_not_matching_type"],
        "failures_by_rule": result.failures,
    }

    if output_dir is not None:
        out = Path(output_dir)
        report["outputs"] = {k: str(v) for k, v in {
            "clean": save_csv(result.valid, out / "clean.csv"),
            "rejected": save_csv(result.rejected, out / "rejected.csv"),
            "profile": save_csv(col_profile, out / "profile.csv"),
            "database": save_sqlite({name: result.valid, f"{name}_rejected": result.rejected,
                                     f"{name}_profile": col_profile}, out / f"{name}.db"),
            "inferred_spec": inferred.save(out / "inferred_spec.json"),
            "report": out / "run_report.json",
        }.items()}
        save_report(report, out / "run_report.json")

    return PipelineResult(result.valid, result.rejected, col_profile, inferred, report)


def run(source, spec_path: Path | None = None, output_dir: Path | None = None,
        name: str | None = None, headers: dict | None = None, fallback: Path | None = None,
        strict: bool | None = None) -> PipelineResult:
    """Extract one source (file path or URL) and process it."""
    name = standardise_name(name or source_name(source))
    spec = Spec.load(spec_path) if spec_path else None
    raw = extract(source, headers=headers, fallback=fallback)
    return process(raw, name, spec, output_dir or config.OUTPUT_DIR / name, strict, str(source))


# --- CLI -------------------------------------------------------------------------

def markdown_summary(report: dict) -> str:
    """Short Markdown summary, shown on the GitHub Actions run page."""
    r = report["rows"]
    lines = [
        f"## Pipeline run: `{report['name']}`", "",
        f"Source: `{report['source']}`", "",
        "| Rows in | Empty dropped | Duplicates dropped | Valid | Rejected |",
        "|---|---|---|---|---|",
        f"| {r['in']} | {r['empty_dropped']} | {r['duplicates_dropped']} | {r['valid']} | {r['rejected']} |",
    ]
    if report["failures_by_rule"]:
        lines += ["", "**Failures by rule:** " +
                  ", ".join(f"`{k}` {v}" for k, v in report["failures_by_rule"].items())]
    drift = report["schema_drift"]
    if drift and drift["unexpected_columns"]:
        lines += ["", f"**Schema drift:** unexpected columns {drift['unexpected_columns']}"]
    return "\n".join(lines) + "\n"


def parse_header(text: str) -> tuple[str, str]:
    if ":" not in text:
        raise argparse.ArgumentTypeError(f"header must look like 'Name: value', got {text!r}")
    key, value = text.split(":", 1)
    return key.strip(), value.strip()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m pipeline",
        description="Ingest one CSV/JSON file or API URL, then clean, validate, profile and save it.",
        epilog="Exit codes: 0 ok, 3 source missing, 4 schema drift, 5 quality gate failed.",
    )
    p.add_argument("source", help="path to a .csv/.tsv/.txt/.json/.jsonl file, or an http(s) URL")
    p.add_argument("--spec", type=Path, help="JSON spec with column types and rules (see schema.py)")
    p.add_argument("--name", help="name for outputs (default: from the file or URL)")
    p.add_argument("--out", type=Path, help="output folder (default: output/<name>)")
    p.add_argument("--header", action="append", type=parse_header, default=[], metavar="'NAME: VALUE'",
                   help="HTTP header for API sources; repeatable; $VARS are read from the environment")
    p.add_argument("--fallback", type=Path, help="file to use if the URL can't be fetched")
    p.add_argument("--strict-schema", action="store_true", default=None,
                   help="fail on unexpected columns (needs --spec)")
    p.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=args.log_level,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    try:
        result = run(args.source, args.spec, args.out, args.name, dict(args.header),
                     args.fallback, args.strict_schema)
    except SchemaError as exc:
        log.error("Schema drift: %s", exc)
        return EXIT_SCHEMA
    except DataQualityError as exc:
        log.error("Quality gate failed: %s", exc)
        return EXIT_QUALITY
    except (FileNotFoundError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
        log.error("Source problem: %s", exc)
        return EXIT_SOURCE

    report = result.report
    if summary_file := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary_file, "a", encoding="utf-8") as f:
            f.write(markdown_summary(report))

    r = report["rows"]
    log.info("Done: %d of %d rows valid, %d rejected. Results in %s",
             r["valid"], r["in"], r["rejected"], Path(report["outputs"]["clean"]).parent)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
