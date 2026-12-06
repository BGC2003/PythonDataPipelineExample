"""Every example in examples/ runs cleanly with its spec, catching exactly the
problems planted in it. Also tests the local example API server."""
import importlib.util
import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from pipeline.run import EXIT_OK, EXIT_SOURCE, main

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"

# Example file -> rows rejected by its spec (one per planted problem).
EXPECTED_REJECTED = {
    "csv/employees.csv": 7,
    "csv/inventory.csv": 6,
    "csv/orders.csv": 8,
    "csv/sales_transactions.csv": 8,
    "csv/sensor_readings.csv": 7,
    "csv/student_grades.csv": 6,
    "api/app_events.jsonl": 6,
    "api/customers.json": 7,
    "api/products.json": 6,
    "api/repositories.json": 6,
    "api/shop_orders.json": 7,
    "api/users.json": 0,
}


def spec_for(path: Path) -> Path:
    return EXAMPLES / "specs" / f"{path.stem}_spec.json"


def test_every_example_is_listed():
    found = {p.relative_to(EXAMPLES).as_posix() for d in ("csv", "api") for p in (EXAMPLES / d).iterdir()}
    assert found == set(EXPECTED_REJECTED)
    for name in found:
        assert spec_for(Path(name)).exists(), f"no spec for {name}"


@pytest.mark.parametrize("name, rejected", EXPECTED_REJECTED.items())
def test_example_with_spec(tmp_path, name, rejected):
    source = EXAMPLES / name
    code = main([str(source), "--spec", str(spec_for(source)), "--out", str(tmp_path), "--log-level", "ERROR"])
    assert code == EXIT_OK
    report = json.loads((tmp_path / "run_report.json").read_text())
    rows = report["rows"]
    assert rows["rejected"] == rejected
    assert rows["in"] == rows["empty_dropped"] + rows["duplicates_dropped"] + rows["valid"] + rows["rejected"]
    # Each planted problem trips exactly one rule.
    assert sum(report["failures_by_rule"].values()) == rejected


@pytest.mark.parametrize("name", EXPECTED_REJECTED)
def test_example_without_spec(tmp_path, name):
    assert main([str(EXAMPLES / name), "--out", str(tmp_path), "--log-level", "ERROR"]) == EXIT_OK


# --- Local API server -------------------------------------------------------------

@pytest.fixture
def api_server():
    spec = importlib.util.spec_from_file_location("serve_api", EXAMPLES / "serve_api.py")
    serve_api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(serve_api)
    serve_api.Handler.api_key = "s3cret"
    server = ThreadingHTTPServer(("127.0.0.1", 0), serve_api.Handler)   # port 0 = any free port
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.mark.parametrize("endpoint", ["products", "customers", "shop_orders", "app_events", "repositories"])
def test_examples_through_local_api(tmp_path, api_server, endpoint):
    code = main([f"{api_server}/{endpoint}", "--spec", str(EXAMPLES / "specs" / f"{endpoint}_spec.json"),
                 "--header", "Authorization: Bearer s3cret", "--out", str(tmp_path), "--log-level", "ERROR"])
    assert code == EXIT_OK
    report = json.loads((tmp_path / "run_report.json").read_text())
    suffix = ".jsonl" if endpoint == "app_events" else ".json"
    assert report["rows"]["rejected"] == EXPECTED_REJECTED[f"api/{endpoint}{suffix}"]


def test_local_api_needs_the_key(tmp_path, api_server, monkeypatch):
    monkeypatch.setattr("pipeline.extract.time.sleep", lambda s: None)
    assert main([f"{api_server}/products", "--out", str(tmp_path), "--log-level", "ERROR"]) == EXIT_SOURCE
