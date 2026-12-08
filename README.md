# Data Pipeline: any CSV, JSON file or API

[![Data pipeline](../../actions/workflows/pipeline.yml/badge.svg)](../../actions/workflows/pipeline.yml)

Python for processing, automation and validation. Point it at **one source** of any shape and it will:

- **Ingest** a CSV/TSV/TXT file (delimiter detected), a JSON or JSON Lines file, or an http(s) URL
  (JSON API or a CSV link), with retries, optional auth headers and an optional fallback file
- **Infer** each column's type (whole number, decimal, date, true/false, text)
- **Clean** it: consistent column names, trimmed text, `"N/A"`/`"null"`/blank → empty,
  currency like `$1,250.00`, mixed date formats, empty and duplicate rows
- **Validate** it: values that don't match their type, plus optional rules from a **spec** file
  (required, unique, min/max, allowed values, regex patterns) and **schema drift** detection
- **Profile** every column and **load** the results to CSV, SQLite and a JSON run report
- Ships with **pytest tests**, a **CLI**, a **scheduled GitHub Actions workflow** and a drag-and-drop **GUI**

```
extract ──► tidy ──► schema drift ──► clean ──► validate ──► profile ──► load
file/URL    names,   vs. spec:        convert   type checks  per-column  CSV, SQLite,
            nulls    missing/new/     types,    + spec rules stats       report, inferred
                     changed cols     dedupe    + quality gate           spec
```

## Setup

Tool-generated folders (the virtual environment and pytest's cache) live in `essential_imports/`.

```powershell
python -m venv essential_imports\.venv
essential_imports\.venv\Scripts\Activate.ps1
pip install -r requirements.txt        # or requirements-gui.txt to include the GUI
```

### Use it from another project

The package can be installed straight from GitHub. That gives you `import pipeline`,
`python -m pipeline ...` and a `data-pipeline` command:

```powershell
pip install "data-pipeline-example @ git+https://github.com/BGC2003/PythonDataPipelineExample.git"
```

My [star-schema model](https://github.com/BGC2003/retail-star-schema-model) installs it this way to clean
its raw extracts before modelling them.

## CLI

```powershell
python -m pipeline examples/csv/orders.csv                                   # no rules: infer and check types
python -m pipeline examples/csv/orders.csv --spec examples/specs/orders_spec.json  # with rules
python -m pipeline https://jsonplaceholder.typicode.com/users
python -m pipeline https://api.example.com/items --header "Authorization: Bearer $API_TOKEN"
python -m pipeline --help
```

| Option | Meaning |
|---|---|
| `SOURCE` | A `.csv`/`.tsv`/`.txt`/`.json`/`.jsonl` file, or an `http(s)://` URL |
| `--spec FILE` | Column types and rules (see below). Without it, types are inferred and only type checks run |
| `--name NAME` | Name for outputs (default: taken from the file or URL) |
| `--out DIR` | Output folder (default `output/<name>/`) |
| `--header "Name: value"` | HTTP header for APIs. Repeatable. `$VARS` are read from the environment, so keys stay out of your commands and code |
| `--fallback FILE` | File to use if the URL can't be fetched |
| `--strict-schema` | With a spec: fail on unexpected new columns, not just warn |
| `--log-level LEVEL` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |

**Exit codes**, so a scheduler or CI can tell failures apart:

| Code | Meaning |
|---|---|
| 0 | Success |
| 3 | Source missing, unreachable or unreadable |
| 4 | Schema drift (or the source has no rows) |
| 5 | Quality gate failed (too many rows rejected) |

## Examples

`examples/` holds ready-to-run data with realistic problems planted in it, and a spec for each in
`examples/specs/<name>_spec.json` that catches every one. Run any of them with:

```powershell
python -m pipeline examples/csv/employees.csv --spec examples/specs/employees_spec.json
```

**CSV files** (`examples/csv/`)

| File | Shape | Planted problems |
|---|---|---|
| `employees.csv` | HR export: `£41,500` salaries, three date formats, `Yes`/`No` | Missing name, bad email, negative and non-numeric salary, future start date, misspelt department, duplicate ID, blank and duplicate rows |
| `sales_transactions.csv` | Till export, **semicolon**-separated, 5-digit SKUs with leading zeros | Quantity `0` and `"two"`, missing price, `bitcoin` payment, future sale, bad SKU, unknown store, duplicate ID |
| `sensor_readings.csv` | Weather stations, ISO timestamps | `999.0` fault value, 140% humidity, `ERR` reading, missing temperature, unreadable time, unknown station, negative wind |
| `student_grades.csv` | One row per student per course, `15 Jan 2026` dates, `Y`/`N` | Grade 105 and `absent`, course not offered, missing course, bad email, `31 Feb 2026` |
| `inventory.csv` | SHOUTY headers, names containing commas, `$` costs, 6-digit SKUs | Negative stock, missing cost, `n/a` supplier email, `maybe` as true/false, unknown category, duplicate SKU, blank rows |
| `orders.csv` | The original example: mixed dates, `$1,250.00`, mixed case | Duplicate IDs, missing values, negative amount, future date, bad status |

**API responses** (`examples/api/`)

| File | Shape | Planted problems |
|---|---|---|
| `products.json` | `{"data": [...], "meta": {...}}`, nested price and dimensions, tag lists | Price `N/A`, rating 7.2 of 5, negative stock, currency `XYZ`, future update, duplicate ID, an extra field in one record (schema drift) |
| `customers.json` | Plain list, nested address, `+44` phone numbers | Bad email, missing postcode, unknown country, negative value, future signup, `sometimes` as true/false, duplicate ID |
| `shop_orders.json` | Django-REST-style `{"count", "next", "results": [...]}`, line-item lists, totals as text | Unknown status, total `free` and negative, missing customer, unreadable date, unknown shipping method, duplicate IDs |
| `app_events.jsonl` | **JSON Lines** log stream, nested HTTP details | Level `VERBOSE`, negative latency, HTTP status 700, unreadable time, method `FETCH`, missing service, duplicate event ID |
| `repositories.json` | GitHub-search-style `{"items": [...]}`, nested owner and licence, nulls, URLs | Negative stars, `lots` of forks, homepage `coming soon`, future date, owner type `Robot`, duplicate ID |
| `users.json` | Saved copy of the public test API | None: a clean control |

**A local API.** `examples/serve_api.py` serves `examples/api/` over HTTP, so you can try URL sources
without the internet:

```powershell
python examples/serve_api.py                     # http://localhost:8000, Ctrl+C to stop
python -m pipeline http://localhost:8000/products --spec examples/specs/products_spec.json
```

Add `--api-key s3cret` to make it require `Authorization: Bearer s3cret`, then pass that with
`--header` to practise calling an API that needs a key.

## Outputs (`output/<name>/`)

| File | Contents |
|---|---|
| `clean.csv` | Rows that passed every check, with proper types |
| `rejected.csv` | Rows that failed, with a `rejection_reason` column listing every rule they broke |
| `profile.csv` | One row per column: type, empty count, unique count, min/max/mean, most common value |
| `<name>.db` | SQLite with the clean, rejected and profile tables |
| `run_report.json` | Row counts, column types, schema drift, failures per rule |
| `inferred_spec.json` | The types the pipeline guessed: a ready-made starting point for your own spec |

## Specs: adding rules

A spec is an optional JSON file. Every rule is optional except `type`. Column names are matched after
tidying (`" Order ID "` → `order_id`).

```json
{
  "strict": false,
  "max_reject_rate": 0.5,
  "columns": {
    "order_id":   {"type": "int", "required": true, "unique": true},
    "amount":     {"type": "float", "min": 0, "max": 10000},
    "order_date": {"type": "date", "max": "today"},
    "status":     {"type": "str", "allowed": ["pending", "shipped", "completed"]},
    "email":      {"type": "str", "pattern": "email"},
    "notes":      {"type": "str", "optional": true}
  }
}
```

| Key | Meaning |
|---|---|
| `type` | `int`, `float`, `date`, `bool` or `str` |
| `required` | The value can't be empty |
| `unique` | No repeated values |
| `min` / `max` | For numbers and dates. `"today"` works for dates (`max: "today"` rejects future dates) |
| `allowed` | List of permitted values (not case-sensitive) |
| `pattern` | A regular expression the whole value must match, or `"email"` / `"url"` |
| `optional` | The column may be absent without counting as drift |
| `strict` | Fail on unexpected columns |
| `max_reject_rate` | Quality gate for this source (0 to 1) |

**Quickest way to write one:** run once without a spec, copy `output/<name>/inferred_spec.json`,
add rules, then pass it with `--spec`. The GUI lets you do the same in a table and download the result.

## Validation design

Checks happen at three levels, from the whole source down to single rows:

1. **Schema drift** (with a spec, before cleaning):
   - Missing column → run stops (unless the column is `optional`)
   - **Type drift**: more than 50% of a column's values don't match its spec type → run stops
   - Unexpected new column → warning, or run stops with `strict`
2. **Row rules** (after cleaning): values that don't match their column's type, plus the spec's rules.
   Bad rows are not silently dropped. They go to `rejected.csv` with every rule they broke.
3. **Quality gate:** if more than `max_reject_rate` (default 50%) of rows are rejected, the run fails
   instead of saving data that can't be trusted.

**How types are inferred:** a column gets a type if at least 80% of its values parse as it. Number
columns with leading zeros (`007`, postcodes) stay text, and only date-shaped values are tried as
dates, so phone numbers and codes aren't misread. A spec's types always win over inferred ones.

## Tests

```powershell
pytest
```

| File | Covers |
|---|---|
| `tests/test_extract.py` | CSV/TSV/JSON/JSON Lines files, wrapped JSON, nested JSON, APIs (mocked), retries, fallback, headers |
| `tests/test_parsing.py` | Type inference and conversion |
| `tests/test_schema.py` | Specs (load/save/table form) and schema drift |
| `tests/test_validate.py` | Cleaning, every rule type, rejection reasons, quality gate |
| `tests/test_cli.py` | End-to-end runs, outputs, every exit code, `python -m pipeline` |
| `tests/test_examples.py` | Every example, with and without its spec, from files and through the local API |

## Scheduled runs (GitHub Actions)

`.github/workflows/pipeline.yml`:

- **On every push to `main` and every pull request:** runs the tests.
- **Every day at 06:00 UTC:** runs the tests, then three groups of sources in parallel: every example
  file with its spec, the example API through `serve_api.py` (with an API key), and a live public API.
  Add your own sources to the `run-examples` job. A non-zero exit code fails the job, so GitHub emails
  you when the data breaks.
- **Manually from the Actions tab:** "Run workflow" lets you type any source, spec and strict setting.
- Each run shows a summary table on its page. The output folder is uploaded as a downloadable
  artifact for 14 days, **even when the run fails**.
- For APIs that need a key, store it in the repository's secrets and pass it as a header
  (instructions are in a comment in the workflow).

The workflow expects this folder to be the root of the repository. Scheduled runs only fire on the
default branch.

## Drag-and-drop GUI

```powershell
pip install -r requirements-gui.txt
streamlit run app.py
```

1. Drag in a file, or enter an API URL (with an optional auth header) and click **Fetch**.
2. Check the preview and the inferred column types.
3. Optionally add rules in the table (or upload a spec), then click **Run pipeline**.
4. Browse and download the clean data, rejected rows, profile, report and your spec.

## Layout

| File | Step | What it does |
|---|---|---|
| `pipeline/config.py` | — | Default thresholds, timeouts and folders |
| `pipeline/extract.py` | Extract | Files and URLs → a table; flattens nested JSON |
| `pipeline/parsing.py` | — | Name tidying, null tokens, type inference and conversion |
| `pipeline/schema.py` | Schema | Specs (JSON and table form), inference, drift detection |
| `pipeline/clean.py` | Clean | Tidy, convert types, drop empty and duplicate rows |
| `pipeline/validate.py` | Validate | Type checks, spec rules, rejection reasons, quality gate |
| `pipeline/profile.py` | Profile | Per-column summary |
| `pipeline/load.py` | Load | CSV, SQLite, JSON report |
| `pipeline/run.py` | — | Runs the steps in order; the CLI |
| `app.py` | — | Streamlit GUI |
| `examples/` | — | Sample CSV files, API responses, a spec for each, and a local API server (see [Examples](#examples)) |
