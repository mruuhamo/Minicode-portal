"""Dev server guard: POST/PATCH need a JSON content type, so plain cross-site form posts are refused."""

from __future__ import annotations

import threading
from http.server import ThreadingHTTPServer

import httpx

from minicode.api.__main__ import make_handler
from minicode.api.routes import ApiResponse


class _Api:
    def handle(self, req):  # noqa: ANN001, ANN201
        return ApiResponse(200, {"ok": True, "method": req.method})


def test_dev_server_requires_json_for_writes() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(_Api(), "http://localhost:5173"))  # type: ignore[arg-type]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/api/manage/reindex"
    try:
        assert httpx.post(base, content=b"a=1", headers={"Content-Type": "application/x-www-form-urlencoded"}).status_code == 415
        assert httpx.post(base, content=b"{}", headers={"Content-Type": "application/json"}).status_code == 200
        assert httpx.get(base).status_code == 200
    finally:
        server.shutdown()
