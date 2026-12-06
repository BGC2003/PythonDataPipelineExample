"""Extract step: load ONE source into a DataFrame.

A source can be:
  - a CSV / TSV / TXT file      (delimiter detected automatically)
  - a JSON or JSON Lines file   (a list of records, or an object wrapping one)
  - an http(s) URL              (an API returning JSON or JSON Lines, or a link to a CSV file)
"""
import csv
import io
import json
import logging
import os
import time
from pathlib import Path

import pandas as pd
import requests

from . import config

log = logging.getLogger(__name__)

# Keys APIs commonly wrap their list of records in: {"data": [...]}, {"results": [...]}
WRAPPER_KEYS = ("data", "results", "items", "records", "rows", "value", "entries")


def is_url(source) -> bool:
    return str(source).lower().startswith(("http://", "https://"))


def source_name(source) -> str:
    """A short name for the source, used for output folders and table names."""
    text = str(source).rstrip("/")
    if is_url(text):
        text = text.split("?")[0].rsplit("/", 1)[-1] or "api"
    return Path(text).stem or "data"


def extract(source, headers: dict | None = None, fallback: Path | None = None) -> pd.DataFrame:
    if is_url(source):
        return extract_url(str(source), headers=headers, fallback=fallback)
    return extract_file(Path(source))


# --- Files ---------------------------------------------------------------------

def extract_file(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"Source not found: {path}")
    df = extract_bytes(path.read_bytes(), path.name)
    log.info("Extracted %d rows x %d columns from %s", len(df), df.shape[1], path.name)
    return df


def extract_bytes(data: bytes, filename: str) -> pd.DataFrame:
    """Read file contents already in memory (e.g. a GUI upload). The file
    extension decides the format: .json, .jsonl/.ndjson, anything else is CSV-like."""
    suffix = Path(filename).suffix.lower()
    if suffix == ".json":
        return records_to_frame(json.loads(data.decode("utf-8-sig")))
    if suffix in (".jsonl", ".ndjson"):
        lines = data.decode("utf-8-sig").splitlines()
        return records_to_frame([json.loads(line) for line in lines if line.strip()])
    return read_delimited(data)


def read_delimited(data: bytes) -> pd.DataFrame:
    """Read CSV-like text with every column as text (typing happens later),
    detecting the delimiter (, ; tab |) and falling back to Latin-1 encoding."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    return pd.read_csv(io.StringIO(text), sep=detect_delimiter(text), dtype=str,
                       keep_default_na=False, skip_blank_lines=True)


def detect_delimiter(text: str) -> str:
    """Pick , ; tab or | from a sample of the file. Defaults to a comma
    (which also covers single-column files)."""
    sample = "\n".join(text.splitlines()[:50])
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        return ","


# --- APIs ----------------------------------------------------------------------

def extract_url(url: str, headers: dict | None = None, fallback: Path | None = None,
                timeout: int = config.API_TIMEOUT_SECONDS,
                retries: int = config.API_RETRIES) -> pd.DataFrame:
    """GET a URL with retries and exponential backoff. JSON responses are
    flattened into a table; CSV responses are read like a CSV file. If every
    attempt fails and a fallback file is given, that file is used instead."""
    headers = {k: os.path.expandvars(v) for k, v in (headers or {}).items()}  # "$TOKEN" -> secret
    last_error = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.get(url, headers=headers, timeout=timeout)
            resp.raise_for_status()
            content_type = resp.headers.get("content-type", "").lower()
            path = url.split("?")[0].lower()
            if "csv" in content_type or path.endswith((".csv", ".tsv", ".txt")):
                df = read_delimited(resp.content)
            elif "ndjson" in content_type or "jsonl" in content_type or path.endswith((".jsonl", ".ndjson")):
                df = extract_bytes(resp.content, "response.jsonl")
            else:
                df = records_to_frame(resp.json())
            log.info("Fetched %d rows x %d columns from %s", len(df), df.shape[1], url)
            return df
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            log.warning("Request attempt %d/%d failed: %s", attempt, retries, exc)
            if attempt < retries:
                time.sleep(2 ** (attempt - 1))   # 1s, 2s, 4s...

    if fallback is not None:
        log.warning("Using fallback file: %s", fallback)
        return extract_file(Path(fallback))
    raise RuntimeError(f"Could not fetch {url}: {last_error}")


def find_records(data):
    """Return the list of records inside a JSON response."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in WRAPPER_KEYS:
            if isinstance(data.get(key), list):
                return data[key]
        lists = [v for v in data.values() if isinstance(v, list) and v and isinstance(v[0], dict)]
        if len(lists) == 1:
            return lists[0]
        return [data]   # a single record
    raise ValueError(f"Expected JSON records, got {type(data).__name__}")


def records_to_frame(data) -> pd.DataFrame:
    records = find_records(data)
    if records and not all(isinstance(r, dict) for r in records):
        return pd.DataFrame({"value": records})
    # Flatten nested objects: {"address": {"city": ...}} -> column "address.city"
    df = pd.json_normalize(records)
    # Lists (e.g. "tags": ["a", "b"]) can't be compared or saved to a table: store them as JSON text.
    for col in df.columns:
        if df[col].map(lambda v: isinstance(v, (list, dict))).any():
            df[col] = df[col].map(lambda v: json.dumps(v) if isinstance(v, (list, dict)) else v)
    return df
