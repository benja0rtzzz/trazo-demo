"""The page's proxy: each business's path reaches its own upstream with the caller's own token, and a foreign Host
is refused. Offline, stub upstreams."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from proxy import make_proxy


def _stub(name: str) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            body = json.dumps({"name": name, "path": self.path, "auth": self.headers.get("Authorization")}).encode()
            self.send_response(401 if self.path == "/no" else 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


@pytest.fixture
def base():
    stubs = {name: _stub(name) for name in ("parking", "dentist")}
    proxy = make_proxy(0, {name: s.server_port for name, s in stubs.items()})
    servers = [*stubs.values(), proxy]
    for s in servers:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{proxy.server_port}"
    for s in servers:
        s.shutdown()
        s.server_close()


@pytest.mark.parametrize("business", ["parking", "dentist"])
def test_each_path_reaches_its_own_api_with_the_callers_token(base, business):
    r = httpx.get(f"{base}/api/{business}/turns?after=1", headers={"Authorization": f"Bearer {business}-t"})
    assert r.json() == {"name": business, "path": "/turns?after=1", "auth": f"Bearer {business}-t"}


def test_status_page_unknown_business_and_foreign_host(base):
    assert httpx.get(f"{base}/api/parking/no").status_code == 401
    assert "trazo" in httpx.get(f"{base}/viewer/").text
    assert httpx.get(f"{base}/api/bakery/info").status_code == 404
    assert httpx.get(f"{base}/api/parking/info", headers={"Host": "evil.example"}).status_code == 400
