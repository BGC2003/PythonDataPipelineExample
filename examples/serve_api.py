"""A tiny local API that serves the files in examples/api/, so you can try the
pipeline against real URLs without the internet.

    python examples/serve_api.py                 # http://localhost:8000
    python examples/serve_api.py --port 9000
    python examples/serve_api.py --api-key s3cret   # require "Authorization: Bearer s3cret"

Then, in another terminal:

    python -m pipeline http://localhost:8000/products --spec examples/specs/products_spec.json
    python -m pipeline http://localhost:8000/products --header "Authorization: Bearer s3cret"

Endpoints are the file names without their extension (/products, /customers,
/shop_orders, /app_events, /repositories). Visit / for the list.
"""
import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

API_DIR = Path(__file__).resolve().parent / "api"
CONTENT_TYPES = {".json": "application/json", ".jsonl": "application/x-ndjson"}


def endpoints() -> dict[str, Path]:
    return {p.stem: p for p in sorted(API_DIR.iterdir()) if p.suffix in CONTENT_TYPES}


class Handler(BaseHTTPRequestHandler):
    api_key: str | None = None

    def send(self, status: int, body: bytes, content_type: str = "application/json"):
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status: int, data):
        self.send(status, json.dumps(data, indent=2).encode())

    def do_GET(self):
        if self.api_key and self.headers.get("Authorization") != f"Bearer {self.api_key}":
            return self.send_json(401, {"error": "missing or wrong API key"})

        path = self.path.split("?")[0].strip("/")
        available = endpoints()
        if path == "":
            host = self.headers.get("Host", "localhost")
            return self.send_json(200, {"endpoints": [f"http://{host}/{name}" for name in available]})

        file = available.get(Path(path).stem)
        if file is None:
            return self.send_json(404, {"error": f"no endpoint /{path}", "try": list(available)})
        self.send(200, file.read_bytes(), CONTENT_TYPES[file.suffix])


def main():
    parser = argparse.ArgumentParser(description="Serve examples/api/ as a local API.")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--api-key", help="require this key as 'Authorization: Bearer <key>'")
    args = parser.parse_args()

    Handler.api_key = args.api_key
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Serving {len(endpoints())} endpoints at http://localhost:{args.port}/ (Ctrl+C to stop)")
    for name in endpoints():
        print(f"  http://localhost:{args.port}/{name}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
