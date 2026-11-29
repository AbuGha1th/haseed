"""Haseed must refuse requests a website could make. Run: .venv/bin/python tests/test_requests.py"""
import os
import sys
import threading
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import server  # noqa: E402

srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
port = srv.server_address[1]


def status(path, **headers):
    c = HTTPConnection("127.0.0.1", port)
    c.request("GET", path, headers=headers)
    return c.getresponse().status


ok = f"localhost:{port}"
assert status("/api/whoami", Host=ok) == 200, "own page"
assert status("/api/whoami", Host=f"127.0.0.1:{port}", **{"Sec-Fetch-Site": "same-origin"}) == 200, "own page fetch"
assert status("/", Host=ok, **{"Sec-Fetch-Site": "cross-site"}) == 200, "opening the page from a link"
assert status("/api/whoami", Host=f"attacker.example:{port}") == 403, "DNS rebinding"
assert status("/", Host=f"attacker.example:{port}") == 403, "DNS rebinding, page"
assert status("/api/recent", Host=ok, **{"Sec-Fetch-Site": "cross-site"}) == 403, "another site"
assert status("/api/start?url=x", Host=ok, **{"Sec-Fetch-Site": "same-site"}) == 403, "another local port"
print("all request tests pass")
