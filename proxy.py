"""One address for the page, in front of one Loom API per business. Stdlib only.

Run: ``python proxy.py [--port 8000] parking=8001 dentist=8002 barbershop=8003``.

    GET /viewer/              the page (web/index.html)
    /api/<business>/<path>    forwarded to that business's Loom API as /<path>, the WebSocket /stream included

It holds no token: the page sends each business's own ``Authorization`` header (or WebSocket subprotocol) and the
proxy passes it through, so one business's token opens nothing at another. Loom's own Host check sees the upstream
address, so the proxy checks the browser's Host itself (127.0.0.1 or localhost only, no DNS rebinding).
"""

from __future__ import annotations

import argparse
import http.client
import select
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

PAGE = Path(__file__).resolve().parent / "web" / "index.html"
TIMEOUT = 600.0  # a turn waits for the model


def make_proxy(port: int, upstreams: dict[str, int], host: str = "127.0.0.1") -> ThreadingHTTPServer:
    """A server on `port` (0 picks a free one) forwarding /api/<name>/ to 127.0.0.1:upstreams[name]."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def _send(self, status: int, body: bytes, content_type: str = "text/plain; charset=utf-8") -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _route(self) -> None:
            mine = self.server.server_address[1]
            if self.headers.get("Host") not in (f"127.0.0.1:{mine}", f"localhost:{mine}"):
                return self._send(400, b"invalid host header")
            if self.command == "GET" and self.path.split("?")[0] in ("/", "/viewer", "/viewer/"):
                return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            parts = self.path.split("/", 3)  # "", "api", business, rest
            if len(parts) < 4 or parts[1] != "api" or parts[2] not in upstreams:
                return self._send(404, b"not found")
            upstream, path = upstreams[parts[2]], "/" + parts[3]
            if (self.headers.get("Upgrade") or "").lower() == "websocket":
                return self._tunnel(upstream, path)
            self._forward(upstream, path)

        def _forward(self, upstream: int, path: str) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            headers = {k: self.headers[k] for k in ("Authorization", "Content-Type") if self.headers.get(k)}
            conn = http.client.HTTPConnection("127.0.0.1", upstream, timeout=TIMEOUT)
            try:
                conn.request(self.command, path, body=body or None, headers=headers)
                response = conn.getresponse()
                data = response.read()
            except OSError:
                return self._send(502, b"that business's Loom API is not answering")
            finally:
                conn.close()
            self._send(response.status, data, response.getheader("Content-Type") or "application/json")

        def _tunnel(self, upstream: int, path: str) -> None:
            """Pass the handshake on with the upstream's Host, then copy bytes both ways until either side ends."""
            self.close_connection = True
            try:
                remote = socket.create_connection(("127.0.0.1", upstream), timeout=10)
            except OSError:
                return self._send(502, b"that business's Loom API is not answering")
            with remote:
                lines = [f"GET {path} HTTP/1.1", f"Host: 127.0.0.1:{upstream}"]
                lines += [f"{k}: {v}" for k, v in self.headers.items() if k.lower() != "host"]
                remote.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
                remote.settimeout(None)
                pair = {remote: self.connection, self.connection: remote}
                try:
                    while True:
                        for source in select.select(list(pair), [], [])[0]:
                            chunk = source.recv(65536)
                            if not chunk:
                                return
                            pair[source].sendall(chunk)
                except OSError:
                    return

        do_GET = do_POST = _route

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("upstreams", nargs="+", metavar="business=port")
    args = parser.parse_args()
    upstreams = {name: int(port) for name, _, port in (u.partition("=") for u in args.upstreams)}
    make_proxy(args.port, upstreams).serve_forever()


if __name__ == "__main__":
    main()
