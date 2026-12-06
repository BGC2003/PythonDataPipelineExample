"""Drag-and-drop GUI for the pipeline.

    streamlit run app.py
"""
import json
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

from pipeline import config
from pipeline.clean import tidy
from pipeline.extract import extract_bytes, extract_url, source_name
from pipeline.parsing import TYPES
from pipeline.run import process
from pipeline.schema import SchemaError, Spec, infer_spec
from pipeline.validate import DataQualityError

st.set_page_config(page_title="Data Pipeline", layout="wide")
st.title("Data Pipeline")
st.caption("Load one CSV/JSON file or API, optionally add rules, then run: "
           "clean → validate → profile → save.")


@st.cache_data(show_spinner=False)
def read_upload(data: bytes, filename: str) -> pd.DataFrame:
    return extract_bytes(data, filename)


def fail(message: str):
    st.error(message)
    st.stop()


# --- 1. Source -----------------------------------------------------------------
st.subheader("1. Source")
file_tab, url_tab = st.tabs(["Upload a file", "API / URL"])

with file_tab:
    upload = st.file_uploader("Drag and drop a .csv, .tsv, .txt, .json or .jsonl file",
                              type=["csv", "tsv", "txt", "json", "jsonl", "ndjson"])
    upload_id = f"file:{upload.name}:{upload.size}" if upload else None
    # Only switch to the file when a new one is dropped, so a later URL fetch isn't overridden.
    if upload is not None and st.session_state.get("last_upload") != upload_id:
        try:
            raw = read_upload(upload.getvalue(), upload.name)
        except Exception as exc:
            fail(f"Couldn't read {upload.name}: {exc}")
        st.session_state["last_upload"] = upload_id
        st.session_state["source"] = {"id": upload_id, "label": upload.name,
                                      "name": source_name(upload.name), "raw": raw}

with url_tab:
    url = st.text_input("URL of a JSON API or a CSV file",
                        placeholder="https://jsonplaceholder.typicode.com/users")
    h1, h2 = st.columns([1, 2])
    header_name = h1.text_input("Header name (optional)", placeholder="Authorization")
    header_value = h2.text_input("Header value", placeholder="Bearer your-token", type="password")
    if st.button("Fetch"):
        if not url.strip():
            fail("Enter a URL first.")
        headers = {header_name.strip(): header_value} if header_name.strip() else None
        try:
            with st.spinner("Fetching..."):
                raw = extract_url(url.strip(), headers=headers, retries=2)
        except Exception as exc:
            fail(f"Couldn't fetch the URL: {exc}")
        st.session_state["source"] = {"id": f"url:{url.strip()}", "label": url.strip(),
                                      "name": source_name(url.strip()), "raw": raw}

source = st.session_state.get("source")
if source is None:
    st.info("Drop a file or fetch a URL to begin.")
    st.stop()

# Forget old results when the source changes.
if st.session_state.get("results_for") != source["id"]:
    st.session_state.pop("results", None)

raw: pd.DataFrame = source["raw"]
st.success(f"Loaded **{source['label']}**: {len(raw):,} rows × {raw.shape[1]} columns")
with st.expander("Preview raw data", expanded=False):
    st.dataframe(raw.head(200), width="stretch")

# --- 2. Rules ------------------------------------------------------------------
st.subheader("2. Column types and rules (optional)")
st.caption("Types were inferred from the data. Tick or fill in rules to validate more, or leave as is. "
           "min/max work on numbers and dates (`today` is allowed); allowed values are comma-separated; "
           "pattern is a regex, or `email` / `url`.")

spec_upload = st.file_uploader("Or load a saved spec (.json)", type=["json"], key="spec_upload")
try:
    base_spec = Spec.from_dict(json.loads(spec_upload.getvalue())) if spec_upload else infer_spec(tidy(raw))
except Exception as exc:
    fail(f"That spec file isn't valid: {exc}")

editor_key = f"rules:{source['id']}:{spec_upload.name if spec_upload else 'inferred'}"
table = st.data_editor(
    base_spec.to_table(), key=editor_key, hide_index=True, width="stretch", num_rows="fixed",
    column_config={
        "column": st.column_config.TextColumn("column", disabled=True),
        "type": st.column_config.SelectboxColumn("type", options=list(TYPES), required=True),
        "required": st.column_config.CheckboxColumn("required", help="Value can't be empty"),
        "unique": st.column_config.CheckboxColumn("unique", help="No repeated values"),
        "min": st.column_config.TextColumn("min"),
        "max": st.column_config.TextColumn("max"),
        "allowed": st.column_config.TextColumn("allowed", help="Comma-separated list"),
        "pattern": st.column_config.TextColumn("pattern", help="Regex, or email / url"),
        "optional": st.column_config.CheckboxColumn("optional", help="Column may be missing"),
    },
)

c1, c2 = st.columns(2)
strict = c1.checkbox("Strict schema: fail if the data has columns not in this table",
                     value=base_spec.strict)
max_reject = c2.slider("Quality gate: fail if more than this share of rows is rejected",
                       0.0, 1.0, float(base_spec.max_reject_rate), 0.05)

try:
    spec = Spec.from_table(table, strict=strict, max_reject_rate=max_reject)
except Exception as exc:
    fail(f"Check the rules table: {exc}")

st.download_button("Download this spec (use it with --spec on the command line)",
                   json.dumps(spec.to_dict(), indent=2, default=str),
                   f"{source['name']}_spec.json", "application/json")

# --- 3. Run --------------------------------------------------------------------
if st.button("Run pipeline", type="primary", width="stretch"):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        try:
            with st.spinner("Running..."):
                result = process(raw, source["name"], spec, out, source_label=source["label"])
        except (SchemaError, DataQualityError) as exc:
            st.session_state.pop("results", None)
            fail(f"**{type(exc).__name__}:** {exc}")
        except Exception as exc:
            st.session_state.pop("results", None)
            st.exception(exc)
            st.stop()
        report = result.report
        db_bytes = Path(report["outputs"]["database"]).read_bytes()
        report.pop("outputs")   # temp-folder paths mean nothing once it's deleted
        st.session_state["results"] = {"result": result, "db": db_bytes}
        st.session_state["results_for"] = source["id"]

# --- 4. Results ----------------------------------------------------------------
saved = st.session_state.get("results")
if not saved:
    st.stop()

result, report = saved["result"], saved["result"].report
rows = report["rows"]
name = report["name"]

st.divider()
st.subheader("3. Results")

drift = report["schema_drift"]
if drift and drift["unexpected_columns"]:
    st.warning(f"Schema drift: columns not in your rules table: {drift['unexpected_columns']} "
               "(allowed; tick Strict schema to fail instead).")

m = st.columns(5)
m[0].metric("Rows in", rows["in"])
m[1].metric("Empty rows dropped", rows["empty_dropped"])
m[2].metric("Duplicates dropped", rows["duplicates_dropped"])
m[3].metric("Valid", rows["valid"])
m[4].metric("Rejected", rows["rejected"])

clean_tab, rejected_tab, profile_tab, report_tab = st.tabs(
    ["Clean data", "Rejected rows", "Column profile", "Run report"])

with clean_tab:
    st.dataframe(result.clean, width="stretch", hide_index=True)
    st.download_button("Download clean.csv", result.clean.to_csv(index=False), f"{name}_clean.csv", "text/csv")

with rejected_tab:
    if result.rejected.empty:
        st.success("No rows were rejected.")
    else:
        st.markdown("**Failures by rule**")
        st.dataframe(pd.DataFrame(list(report["failures_by_rule"].items()), columns=["rule", "rows"]),
                     hide_index=True)
        st.markdown("**Rejected rows**")
        st.dataframe(result.rejected, width="stretch", hide_index=True)
        st.download_button("Download rejected.csv", result.rejected.to_csv(index=False),
                           f"{name}_rejected.csv", "text/csv")

with profile_tab:
    st.dataframe(result.profile, width="stretch", hide_index=True)
    st.download_button("Download profile.csv", result.profile.to_csv(index=False),
                       f"{name}_profile.csv", "text/csv")

with report_tab:
    st.json(report)
    d1, d2 = st.columns(2)
    d1.download_button("Download report (JSON)", json.dumps(report, indent=2, default=str),
                       f"{name}_report.json", "application/json")
    d2.download_button("Download SQLite database", saved["db"], f"{name}.db", "application/octet-stream")
