#!/usr/bin/env python3
"""Post-deployment smoke test for the Minicode Search API (standard library only).

    python scripts/smoke_test.py https://<func>.azurewebsites.net             # anonymous checks only
    python scripts/smoke_test.py https://<func>.azurewebsites.net --token "$TOKEN" --origin https://portal.contoso.com
    python scripts/smoke_test.py http://127.0.0.1:7071 --dev                  # local dev server (AUTH_MODE=dev)

Checks, in order:
  1. GET /api/health is 200 (retried while the app warms up).
  2. Without a token, /api/minicodes is 401 with WWW-Authenticate (skipped with --dev).
  3. With a token (or --dev): /api/me, /api/taxonomy, /api/minicodes, /api/search and /api/minicodes/{id} are 200,
     and every response carries X-Correlation-Id.
  4. With --origin: the CORS preflight allows that origin.

The token is a user or app token for the API (scope Learning.Read, or the app role), e.g.
`az account get-access-token --scope api://<apiClientId>/.default --query accessToken -o tsv`.
Exit code 0 = all checks passed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class Check:
    def __init__(self) -> None:
        self.failures: list[str] = []

    def ok(self, condition: bool, name: str, detail: str = "") -> bool:
        print(("PASS " if condition else "FAIL ") + name + (f"  ({detail})" if detail and not condition else ""))
        if not condition:
            self.failures.append(name)
        return condition


def call(base: str, path: str, token: str | None = None, method: str = "GET",
         headers: dict[str, str] | None = None, timeout: float = 30) -> tuple[int, dict[str, str], Any]:
    req = urllib.request.Request(base.rstrip("/") + path, method=method, headers=dict(headers or {}))
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, hdrs, raw = resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as e:
        status, hdrs, raw = e.code, dict(e.headers.items()), e.read()
    try:
        body: Any = json.loads(raw) if raw else None
    except ValueError:
        body = raw[:200]
    return status, {k.lower(): v for k, v in hdrs.items()}, body


def wait_healthy(base: str, attempts: int, delay: float) -> tuple[int, Any]:
    status, body = 0, None
    for i in range(attempts):
        try:
            status, _, body = call(base, "/api/health", timeout=20)
            if status == 200:
                break
        except (urllib.error.URLError, TimeoutError) as e:
            body = str(e)
        if i < attempts - 1:
            time.sleep(delay)
    return status, body


def run(base: str, token: str | None, dev: bool, origin: str | None, query: str,
        attempts: int = 5, delay: float = 15) -> list[str]:
    c = Check()
    status, body = wait_healthy(base, attempts, delay)
    if not c.ok(status == 200, "health", f"HTTP {status}: {body}"):
        return c.failures  # nothing else will work

    if not dev:
        status, hdrs, _ = call(base, "/api/minicodes")
        c.ok(status == 401 and "www-authenticate" in hdrs, "anonymous request is rejected (401)", f"HTTP {status}")

    if token or dev:
        auth = None if dev else token
        status, hdrs, me = call(base, "/api/me", auth)
        c.ok(status == 200 and isinstance(me, dict), "GET /api/me", f"HTTP {status}")
        c.ok(bool(hdrs.get("x-correlation-id")), "responses carry X-Correlation-Id")
        status, _, tax = call(base, "/api/taxonomy", auth)
        c.ok(status == 200 and isinstance(tax, dict), "GET /api/taxonomy", f"HTTP {status}")
        status, _, listing = call(base, "/api/minicodes?top=5", auth)
        c.ok(status == 200 and isinstance(listing, dict) and "items" in listing, "GET /api/minicodes",
             f"HTTP {status}: {listing}")
        count = listing.get("count", 0) if isinstance(listing, dict) else 0
        c.ok(count > 0, "catalogue is not empty", "0 minicodes - has the backfill + enrichment run?")
        status, _, found = call(base, "/api/search?" + urllib.parse.urlencode({"q": query, "top": 3}), auth)
        c.ok(status == 200 and isinstance(found, dict) and "facets" in found, f"GET /api/search?q={query}",
             f"HTTP {status}: {found}")
        if count:
            first = listing["items"][0]["id"]
            status, _, doc = call(base, f"/api/minicodes/{urllib.parse.quote(first, safe='')}", auth)
            c.ok(status == 200 and isinstance(doc, dict) and doc.get("id") == first, "GET /api/minicodes/{id}",
                 f"HTTP {status}")
    else:
        print("SKIP authenticated checks (no --token / SMOKE_TEST_TOKEN)")

    if origin:
        status, hdrs, _ = call(base, "/api/minicodes", method="OPTIONS",
                               headers={"Origin": origin, "Access-Control-Request-Method": "GET",
                                        "Access-Control-Request-Headers": "authorization"})
        c.ok(hdrs.get("access-control-allow-origin") in (origin, "*"), f"CORS allows {origin}",
             f"HTTP {status}, allow-origin={hdrs.get('access-control-allow-origin')}")
    return c.failures


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Minicode Search API smoke test")
    p.add_argument("base_url", help="API host, e.g. https://func-minicode-prod-xxxx.azurewebsites.net")
    p.add_argument("--token", default=os.environ.get("SMOKE_TEST_TOKEN"), help="bearer token (or SMOKE_TEST_TOKEN)")
    p.add_argument("--dev", action="store_true", help="local dev server with AUTH_MODE=dev (no token, no 401 check)")
    p.add_argument("--origin", help="portal origin whose CORS preflight must be allowed")
    p.add_argument("--query", default="azure", help="search text for the search check")
    p.add_argument("--attempts", type=int, default=5, help="health attempts (15 s apart) while the app starts")
    args = p.parse_args(argv)
    failures = run(args.base_url, args.token, args.dev, args.origin, args.query, attempts=args.attempts)
    print(f"\n{'SMOKE TEST FAILED: ' + ', '.join(failures) if failures else 'SMOKE TEST PASSED'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
