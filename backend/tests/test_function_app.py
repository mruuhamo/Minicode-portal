from __future__ import annotations

import json
from pathlib import Path

import pytest

func = pytest.importorskip("azure.functions")


def _user_function(fn):  # type: ignore[no-untyped-def]
    # v2 programming model decorators wrap the handler in a FunctionBuilder
    return fn.build().get_user_function() if hasattr(fn, "build") else fn


def test_ingest_endpoint_runs_mock_backfill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MINICODE_SOURCE", "mock")
    monkeypatch.setenv("MINICODE_STORAGE", "local")
    monkeypatch.setenv("MINICODE_LOCAL_STORE", str(tmp_path))
    import function_app

    ingest = _user_function(function_app.ingest)
    bad = ingest(func.HttpRequest("POST", "/api/manage/ingest", params={"mode": "nope"}, body=b""))
    assert bad.status_code == 400

    resp = ingest(func.HttpRequest("POST", "/api/manage/ingest", params={"mode": "backfill"}, body=b""))
    body = json.loads(resp.get_body())
    assert resp.status_code == 200 and body["mode"] == "backfill"
    assert body["outcomes"]["ingested_vtt"] == 4 and "items" not in body
    assert (tmp_path / "artifacts" / "chunks").is_dir()


@pytest.fixture
def fa(ingested_blob: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    import shutil

    import function_app

    shutil.copytree(ingested_blob, tmp_path / "blob")
    for k, v in {"MINICODE_SOURCE": "mock", "MINICODE_STORAGE": "local", "MINICODE_DATA_DIR": str(tmp_path), "AUTH_MODE": "dev",
                 "LLM_PROVIDER": "mock", "MINICODE_REPOSITORY": "local", "SEARCH_BACKEND": "local"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("MINICODE_LOCAL_STORE", raising=False)
    function_app._components.cache_clear()
    function_app._api.cache_clear()
    yield function_app
    function_app._components.cache_clear()
    function_app._api.cache_clear()


def test_enrich_and_index_then_http_routes(fa) -> None:  # noqa: ANN001
    result = fa.enrich_and_index()
    assert result["index"]["recordings"] == 7

    search = _user_function(fa.search)
    resp = search(func.HttpRequest("GET", "http://localhost/api/search?q=bicep&top=3", body=b""))
    body = json.loads(resp.get_body())
    assert resp.status_code == 200 and resp.mimetype == "application/json"
    assert body["items"][0]["hits"][0]["startLabel"]

    rid = body["items"][0]["id"]
    manage = _user_function(fa.manage_minicode)
    denied = manage(func.HttpRequest("PATCH", f"http://localhost/api/manage/minicodes/{rid}", headers={"X-Dev-Roles": "none"},
                                     route_params={"id": rid}, body=b'{"title": "x"}'))
    assert denied.status_code == 403
    ok = manage(func.HttpRequest("PATCH", f"http://localhost/api/manage/minicodes/{rid}", route_params={"id": rid},
                                 body=json.dumps({"topics": ["devops-iac"]}).encode()))
    assert ok.status_code == 200 and json.loads(ok.get_body())["topics"] == ["devops-iac"]


class _Out:
    def __init__(self) -> None:
        self.value = None

    def set(self, value) -> None:  # noqa: ANN001
        self.value = value


def test_graph_webhook_function_validates_and_enqueues(monkeypatch: pytest.MonkeyPatch) -> None:
    import function_app

    monkeypatch.setenv("GRAPH_CLIENT_STATE", "s3cret-client-state-value")
    hook = _user_function(function_app.graph_notifications)
    out = _Out()
    resp = hook(func.HttpRequest("POST", "/api/graph/notifications", params={"validationToken": "tok"}, body=b""), out)
    assert resp.status_code == 200 and resp.get_body() == b"tok" and resp.mimetype == "text/plain" and out.value is None

    body = json.dumps({"value": [{"subscriptionId": "s1", "clientState": "s3cret-client-state-value"}]}).encode()
    resp = hook(func.HttpRequest("POST", "/api/graph/notifications", body=body), out)
    assert resp.status_code == 202 and json.loads(out.value)["subscriptionIds"] == ["s1"]

    out = _Out()
    forged = json.dumps({"value": [{"subscriptionId": "s1", "clientState": "nope"}]}).encode()
    assert hook(func.HttpRequest("POST", "/api/graph/notifications", body=forged), out).status_code == 403 and out.value is None


def test_me_and_admin_list_routes(fa) -> None:  # noqa: ANN001
    fa.enrich_and_index()
    me = json.loads(_user_function(fa.me)(func.HttpRequest("GET", "http://localhost/api/me", body=b"")).get_body())
    assert me["isAdmin"] is True
    resp = _user_function(fa.manage_list)(func.HttpRequest("GET", "http://localhost/api/manage/minicodes?needsReview=false",
                                                           body=b""))
    assert resp.status_code == 200 and json.loads(resp.get_body())["count"] == 7
