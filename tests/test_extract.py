"""Extract: files of every format, and APIs (mocked, so tests never need the network)."""
import json

import pytest
import requests

from pipeline import extract as ex


def write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize("name, text", [
    ("comma.csv", "a,b\n1,x\n2,y\n"),
    ("semicolon.csv", "a;b\n1;x\n2;y\n"),
    ("tabs.tsv", "a\tb\n1\tx\n2\ty\n"),
    ("pipes.txt", "a|b\n1|x\n2|y\n"),
])
def test_delimiters_are_detected(tmp_path, name, text):
    df = ex.extract(write(tmp_path, name, text))
    assert list(df.columns) == ["a", "b"] and len(df) == 2


def test_csv_keeps_everything_as_text(tmp_path):
    df = ex.extract(write(tmp_path, "d.csv", 'id,amount\n007,"$1,250.00"\n'))
    assert df["id"][0] == "007" and df["amount"][0] == "$1,250.00"


def test_single_column_csv(tmp_path):
    df = ex.extract(write(tmp_path, "one.csv", "name\nAda\nAlan\n"))
    assert list(df["name"]) == ["Ada", "Alan"]


def test_latin1_csv(tmp_path):
    path = tmp_path / "latin.csv"
    path.write_bytes("city\nMálaga\n".encode("latin-1"))
    assert ex.extract(path)["city"][0] == "Málaga"


def test_json_list_with_nesting_and_lists(tmp_path):
    data = [{"id": 1, "address": {"city": "Leeds"}, "tags": ["a", "b"]}]
    df = ex.extract(write(tmp_path, "d.json", json.dumps(data)))
    assert df["address.city"][0] == "Leeds"
    assert df["tags"][0] == '["a", "b"]'


@pytest.mark.parametrize("wrapped", [
    {"data": [{"id": 1}, {"id": 2}]},
    {"results": [{"id": 1}, {"id": 2}], "count": 2},
    {"meta": {"page": 1}, "people": [{"id": 1}, {"id": 2}]},
])
def test_json_records_inside_an_object(tmp_path, wrapped):
    assert len(ex.extract(write(tmp_path, "d.json", json.dumps(wrapped)))) == 2


def test_single_json_object_is_one_row(tmp_path):
    assert len(ex.extract(write(tmp_path, "d.json", '{"id": 1, "name": "x"}'))) == 1


def test_json_lines(tmp_path):
    df = ex.extract(write(tmp_path, "d.jsonl", '{"id": 1}\n\n{"id": 2}\n'))
    assert list(df["id"]) == [1, 2]


def test_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        ex.extract(tmp_path / "nope.csv")


@pytest.mark.parametrize("source, name", [
    ("data/My Orders.csv", "My Orders"),
    ("https://api.example.com/v1/users?page=2", "users"),
    ("https://example.com/", "example"),
])
def test_source_name(source, name):
    assert ex.source_name(source) == name


# --- APIs (requests.get is replaced with a fake) --------------------------------

class FakeResponse:
    def __init__(self, body, content_type="application/json", status=200):
        self.body, self.status_code = body, status
        self.headers = {"content-type": content_type}
        self.content = body.encode() if isinstance(body, str) else json.dumps(body).encode()

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error")

    def json(self):
        return self.body if not isinstance(self.body, str) else json.loads(self.body)


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(ex.time, "sleep", lambda s: None)


def test_api_json(monkeypatch):
    seen = {}

    def fake_get(url, headers, timeout):
        seen["headers"] = headers
        return FakeResponse({"data": [{"id": 1}, {"id": 2}]})

    monkeypatch.setattr(ex.requests, "get", fake_get)
    monkeypatch.setenv("API_TOKEN", "secret123")
    df = ex.extract("https://api.example.com/items", headers={"Authorization": "Bearer $API_TOKEN"})
    assert len(df) == 2
    assert seen["headers"]["Authorization"] == "Bearer secret123"   # $VAR read from the environment


def test_api_csv_response(monkeypatch):
    monkeypatch.setattr(ex.requests, "get",
                        lambda url, headers, timeout: FakeResponse("a,b\n1,2\n", "text/csv"))
    assert list(ex.extract("https://example.com/export").columns) == ["a", "b"]


def test_api_retries_then_succeeds(monkeypatch, no_sleep):
    calls = iter([requests.ConnectionError("down"), FakeResponse([{"id": 1}])])

    def flaky_get(url, headers, timeout):
        result = next(calls)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(ex.requests, "get", flaky_get)
    assert len(ex.extract("https://api.example.com/x")) == 1


def test_api_fallback_file(monkeypatch, no_sleep, tmp_path):
    monkeypatch.setattr(ex.requests, "get", lambda url, headers, timeout: FakeResponse({}, status=500))
    fallback = write(tmp_path, "backup.json", '[{"id": 1}, {"id": 2}]')
    assert len(ex.extract("https://api.example.com/x", fallback=fallback)) == 2


def test_api_failure_without_fallback(monkeypatch, no_sleep):
    monkeypatch.setattr(ex.requests, "get", lambda url, headers, timeout: FakeResponse({}, status=503))
    with pytest.raises(RuntimeError, match="Could not fetch"):
        ex.extract("https://api.example.com/x")
