"""End-to-end runs through the CLI: outputs and exit codes."""
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

from pipeline.run import EXIT_OK, EXIT_QUALITY, EXIT_SCHEMA, EXIT_SOURCE, main

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"


def run_cli(*args, out: Path) -> int:
    return main([*map(str, args), "--out", str(out), "--log-level", "ERROR"])


def report(out: Path) -> dict:
    return json.loads((out / "run_report.json").read_text())


def write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_csv_without_spec(tmp_path):
    assert run_cli(EXAMPLES / "csv" / "orders.csv", out=tmp_path) == EXIT_OK
    r = report(tmp_path)
    assert r["column_types"] == {"order_id": "int", "user_id": "int", "amount": "float",
                                 "order_date": "date", "status": "str"}
    assert r["failures_by_rule"] == {"order_date_not_date": 1}
    for name in ["clean.csv", "rejected.csv", "profile.csv", "orders.db", "inferred_spec.json"]:
        assert (tmp_path / name).exists()


def test_csv_with_spec(tmp_path):
    assert run_cli(EXAMPLES / "csv" / "orders.csv", "--spec", EXAMPLES / "specs" / "orders_spec.json", out=tmp_path) == EXIT_OK
    r = report(tmp_path)
    assert r["rows"] == {"in": 24, "empty_dropped": 1, "duplicates_dropped": 0, "valid": 15, "rejected": 8}
    rejected = pd.read_csv(tmp_path / "rejected.csv")
    assert "amount_below_min" in rejected["rejection_reason"].tolist()


def test_json_file_with_spec(tmp_path):
    assert run_cli(EXAMPLES / "api" / "users.json", "--spec", EXAMPLES / "specs" / "users_spec.json", out=tmp_path) == EXIT_OK
    assert report(tmp_path)["rows"]["valid"] == 10


def test_sqlite_tables(tmp_path):
    run_cli(EXAMPLES / "api" / "users.json", "--name", "people", out=tmp_path)
    with sqlite3.connect(tmp_path / "people.db") as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {"people", "people_rejected", "people_profile"}


def test_inferred_spec_can_be_reused(tmp_path):
    run_cli(EXAMPLES / "csv" / "orders.csv", out=tmp_path / "first")
    spec = tmp_path / "first" / "inferred_spec.json"
    assert run_cli(EXAMPLES / "csv" / "orders.csv", "--spec", spec, out=tmp_path / "second") == EXIT_OK


def test_profile(tmp_path):
    run_cli(EXAMPLES / "csv" / "orders.csv", out=tmp_path)
    profile = pd.read_csv(tmp_path / "profile.csv", dtype=str, keep_default_na=False).set_index("column")
    assert profile.loc["amount", "type"] == "float"
    assert profile.loc["amount", "min"] == "-15"
    assert profile.loc["status", "most_common"] == "completed"


def test_missing_source(tmp_path):
    assert run_cli(tmp_path / "nope.csv", out=tmp_path) == EXIT_SOURCE


def test_unreadable_json(tmp_path):
    assert run_cli(write(tmp_path, "bad.json", "{not json"), out=tmp_path) == EXIT_SOURCE


def test_empty_source(tmp_path):
    assert run_cli(write(tmp_path, "empty.csv", "a,b\n"), out=tmp_path) == EXIT_SCHEMA


def test_schema_drift_exit_code(tmp_path):
    csv = write(tmp_path, "o.csv", "order_id,user_id,amount,status\n1,1,10,completed\n")
    assert run_cli(csv, "--spec", EXAMPLES / "specs" / "orders_spec.json", out=tmp_path) == EXIT_SCHEMA


def test_strict_schema_exit_code(tmp_path):
    csv = write(tmp_path, "o.csv",
                "order_id,user_id,amount,order_date,status,coupon\n1,1,10,2026-01-01,completed,X\n")
    spec = EXAMPLES / "specs" / "orders_spec.json"
    assert run_cli(csv, "--spec", spec, out=tmp_path / "a") == EXIT_OK
    assert run_cli(csv, "--spec", spec, "--strict-schema", out=tmp_path / "b") == EXIT_SCHEMA


def test_quality_gate_exit_code(tmp_path):
    csv = write(tmp_path, "n.csv", "n\n1\n2\n3\n4\n5\n")
    spec = write(tmp_path, "spec.json", json.dumps({"columns": {"n": {"type": "int", "max": 1}}}))
    assert run_cli(csv, "--spec", spec, out=tmp_path) == EXIT_QUALITY


def test_bad_header_argument():
    with pytest.raises(SystemExit) as exc:
        main(["https://example.com", "--header", "no-colon"])
    assert exc.value.code == 2


def test_runs_as_module(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "pipeline", str(EXAMPLES / "csv" / "orders.csv"), "--out", str(tmp_path),
         "--log-level", "ERROR"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert result.returncode == EXIT_OK, result.stderr


def test_help(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    assert "--spec" in capsys.readouterr().out
