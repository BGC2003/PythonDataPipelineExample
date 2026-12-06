"""Defaults. Everything here can be overridden per run (CLI flags or a spec file)."""
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = PROJECT_ROOT / "examples"
OUTPUT_DIR = PROJECT_ROOT / "output"          # results go in output/<source name>/

# --- API requests ------------------------------------------------------------
API_TIMEOUT_SECONDS = 15
API_RETRIES = 3

# --- Type inference ------------------------------------------------------------
# A column is given a type (int, float, date, bool) if at least this share of
# its non-empty values parse as that type. Otherwise it stays text.
INFER_THRESHOLD = 0.8

# --- Validation ----------------------------------------------------------------
# Schema drift: a spec column counts as "type drift" if more than this share of
# its values no longer parse as the type the spec expects.
TYPE_DRIFT_THRESHOLD = 0.5
# Quality gate: fail the run if more than this share of rows is rejected.
# A spec file can set its own "max_reject_rate".
MAX_REJECT_RATE = 0.5
