import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


def read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class Site:
    """A tiny local site. `routes` maps a path to (status, content type, body, extra headers)."""

    def __init__(self):
        self.routes = {}
        self.hits = []  # (path, user agent)

    def add(self, path, body, status=200, ctype="text/html; charset=utf-8", headers=None):
        self.routes[path] = (status, ctype, body, headers or {})


@pytest.fixture()
def site():
    s = Site()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            s.hits.append((self.path, self.headers.get("User-Agent")))
            status, ctype, body, headers = s.routes.get(self.path, (404, "text/plain", "not found", {}))
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    s.base = f"http://127.0.0.1:{server.server_address[1]}"
    yield s
    server.shutdown()
    server.server_close()
