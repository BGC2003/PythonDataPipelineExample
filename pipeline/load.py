"""Load step: write results to CSV, a SQLite database, and a JSON run report."""
import json
import logging
import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)


def save_csv(df: pd.DataFrame, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)
    log.info("Wrote %d rows -> %s", len(df), path)
    return path


def save_sqlite(tables: dict[str, pd.DataFrame], db_path: Path) -> Path:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as conn:
        for name, df in tables.items():
            df.to_sql(name, conn, if_exists="replace", index=False)
        conn.commit()
    log.info("Wrote tables %s -> %s", list(tables), db_path)
    return db_path


def save_report(report: dict, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    log.info("Wrote run report -> %s", path)
    return path
