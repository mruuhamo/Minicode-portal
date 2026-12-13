from __future__ import annotations

import json
from typing import Any

import pytest

from minicode.api.routes import Api, ApiRequest

BICEP = "Minicode_ Bicep private registry"  # raw title prefix: mock ids hash the date-relative file name
NON_ADMIN = {"X-Dev-Roles": "none"}


@pytest.fixture
def api(indexed) -> Api:  # noqa: ANN001
    return Api(indexed)


def rid(api: Api, prefix: str = BICEP) -> str:
    return next(d["id"] for d in api.c.repository.list() if (d.get("rawTitle") or "").startswith(prefix))


def call(api: Api, method: str, path: str, headers: dict[str, str] | None = None, body: Any = None, **params: str):  # noqa: ANN201
    resp = api.handle(ApiRequest(method, path, {k: [v] for k, v in params.items()}, headers or {},
                                 json.dumps(body).encode() if body is not None else b""))
    return resp.status, resp.body


def test_list_with_filters_and_paging(api) -> None:  # noqa: ANN001
    status, body = call(api, "GET", "/api/minicodes", top="2")
    assert status == 200 and body["count"] == 7 and len(body["items"]) == 2 and "topics" in body["facets"]
    status, body = call(api, "GET", "/api/minicodes", tags="security-identity,ai-genai", **{"from": "2026-06-01"})
    assert status == 200 and body["items"]
    assert all(i["date"] >= "2026-06-01" and {"security-identity", "ai-genai"} & set(i["topics"]) for i in body["items"])
    status, body = call(api, "GET", "/api/minicodes", presenter="Aino Virtanen")
    assert [i["title"] for i in body["items"]] == ["Minicode: Bicep private registry"]


@pytest.mark.parametrize(
    "params",
    [{"tags": "not-a-tag"}, {"contentType": "movie"}, {"top": "500"}, {"skip": "-1"}, {"from": "1.1.2026"}, {"level": "x"},
     {"sort": "random"}],
)
def test_list_rejects_bad_params(api, params) -> None:  # noqa: ANN001
    status, body = call(api, "GET", "/api/minicodes", **params)
    assert status == 400 and body["error"]


def test_search_returns_timestamped_hits_and_facets(api) -> None:  # noqa: ANN001
    status, body = call(api, "GET", "/api/search", q="threat modeling STRIDE")
    assert status == 200 and body["items"][0]["title"] == "Minicode: Threat Modeling"
    hit = body["items"][0]["hits"][0]
    assert {"start", "end", "startLabel", "speakers", "highlights", "url"} <= set(hit)
    assert {"topics", "presenter", "year", "level"} <= set(body["facets"])
    status, body = call(api, "GET", "/api/search", q="threat modeling", tags="devops-iac")
    assert status == 200 and all("devops-iac" in i["topics"] for i in body["items"])
    assert call(api, "GET", "/api/search", q="x" * 301)[0] == 400


def test_get_minicode_and_404(api) -> None:  # noqa: ANN001
    status, body = call(api, "GET", f"/api/minicodes/{rid(api)}")
    assert status == 200 and body["chapters"] and "overrides" not in body
    assert 3 <= len(body["takeaways"]) <= 5 and "[" not in body["summary"]
    assert call(api, "GET", "/api/minicodes/nope")[0] == 404
    assert call(api, "GET", "/api/nothing")[0] == 404
    assert call(api, "DELETE", "/api/minicodes")[0] == 405


def test_full_transcript_lists_every_cue_untruncated(api) -> None:  # noqa: ANN001
    from minicode.enrichment.inputs import mmss
    from minicode.storage import TRANSCRIPTS, get_json, put_json

    rec = rid(api)
    status, body = call(api, "GET", f"/api/minicodes/{rec}/transcript")
    parsed = get_json(api.c.store, TRANSCRIPTS, f"parsed/{rec}.json")
    assert status == 200 and body["timed"] is True
    assert len(body["segments"]) == len([c for c in parsed["cues"] if c["text"].strip()]) > len(call(api, "GET", f"/api/minicodes/{rec}")[1]["chapters"])
    first = body["segments"][0]
    assert first["text"] == parsed["cues"][0]["text"] and first["startLabel"] == mmss(parsed["cues"][0]["start"]) and "speaker" in first

    long_text = "word " * 200
    put_json(api.c.store, TRANSCRIPTS, f"parsed/{rec}.json",
             {**parsed, "source": "uploaded-text", "cues": [{"start": 0, "end": 0, "text": long_text, "speaker": None}]})
    _, body = call(api, "GET", f"/api/minicodes/{rec}/transcript")
    assert body["timed"] is False and body["segments"][0]["text"] == long_text and body["segments"][0]["startLabel"] is None

    api.c.store.delete(TRANSCRIPTS, f"parsed/{rec}.json")  # falls back to the indexed chunks
    _, body = call(api, "GET", f"/api/minicodes/{rec}/transcript")
    assert body["segments"] and len(body["segments"][0]["text"]) > 160

    assert call(api, "PATCH", f"/api/manage/minicodes/{rec}", body={"hidden": True})[0] == 200
    assert call(api, "GET", f"/api/minicodes/{rec}/transcript")[0] == 404
    assert call(api, "GET", "/api/minicodes/nope/transcript")[0] == 404


def test_taxonomy_endpoint(api) -> None:  # noqa: ANN001
    status, body = call(api, "GET", "/api/taxonomy")
    assert status == 200 and {"topic", "content_type", "level", "version"} <= set(body)


def test_admin_requires_role(api) -> None:  # noqa: ANN001
    rec = rid(api)
    assert call(api, "PATCH", f"/api/manage/minicodes/{rec}", NON_ADMIN, {"title": "x"})[0] == 403
    assert call(api, "GET", f"/api/manage/minicodes/{rec}", NON_ADMIN)[0] == 403
    assert call(api, "POST", "/api/manage/reindex", NON_ADMIN)[0] == 403
    assert call(api, "GET", "/api/minicodes", NON_ADMIN)[0] == 200


def test_admin_patch_updates_search_and_survives_reenrichment(api) -> None:  # noqa: ANN001
    rec = rid(api)
    status, body = call(api, "PATCH", f"/api/manage/minicodes/{rec}", body={"title": "Bicep registries in practice",
                                                                            "topics": ["devops-iac"]})
    assert status == 200 and body["title"] == "Bicep registries in practice" and set(body["overriddenFields"]) >= {"title", "topics"}
    assert body["audit"][-1]["user"] == "dev.user@localhost"
    _, found = call(api, "GET", "/api/search", q="registries in practice")
    assert found["items"][0]["title"] == "Bicep registries in practice"
    status, body = call(api, "POST", "/api/manage/enrich", body={"force": True, "ids": [rec]})
    assert status == 200 and body["enrichment"]
    _, view = call(api, "GET", f"/api/minicodes/{rec}")
    assert view["title"] == "Bicep registries in practice" and view["topics"] == ["devops-iac"]
    status, body = call(api, "PATCH", f"/api/manage/minicodes/{rec}", body={"title": None})  # clear override
    assert status == 200 and body["title"] == "Minicode: Bicep private registry"


@pytest.mark.parametrize("patch", [{"topics": ["made-up"]}, {"rawTitle": "x"}, {}, {"level": 250}, {"hidden": "yes"}])
def test_admin_patch_validation(api, patch) -> None:  # noqa: ANN001
    assert call(api, "PATCH", f"/api/manage/minicodes/{rid(api)}", body=patch)[0] == 400


def test_admin_hide_removes_from_public(api) -> None:  # noqa: ANN001
    rec = rid(api)
    assert call(api, "PATCH", f"/api/manage/minicodes/{rec}", body={"hidden": True})[0] == 200
    assert call(api, "GET", f"/api/minicodes/{rec}")[0] == 404
    assert call(api, "GET", f"/api/manage/minicodes/{rec}")[0] == 200
    _, body = call(api, "GET", "/api/minicodes")
    assert rec not in {i["id"] for i in body["items"]} and body["count"] == 6


def test_invalid_json_body(api) -> None:  # noqa: ANN001
    bad = api.handle(ApiRequest("PATCH", f"/api/manage/minicodes/{rid(api)}", body=b"{not json"))
    assert bad.status == 400 and "invalid JSON" in bad.body["error"]


def test_missing_index_is_503(demo) -> None:  # noqa: ANN001
    assert Api(demo).handle(ApiRequest("GET", "/api/search", {"q": ["bicep"]})).status == 503

def test_me_reports_roles_and_admin_flag(api) -> None:  # noqa: ANN001
    status, body = call(api, "GET", "/api/me")
    assert status == 200 and body["isAdmin"] is True and body["isDev"] is True and "Learning.Admin" in body["roles"]
    status, body = call(api, "GET", "/api/me", NON_ADMIN)
    assert status == 200 and body["isAdmin"] is False and body["roles"] == []


def test_admin_list_filters_and_requires_role(api) -> None:  # noqa: ANN001
    assert call(api, "GET", "/api/manage/minicodes", NON_ADMIN)[0] == 403
    status, body = call(api, "GET", "/api/manage/minicodes")
    assert status == 200 and body["count"] == body["counts"]["total"] == 7
    row = body["items"][0]
    assert {"id", "title", "rawTitle", "needsReview", "reviewReasons", "overriddenFields", "enrichedAt", "hidden"} <= set(row)
    dates = [i["date"] for i in body["items"]]
    assert dates == sorted(dates, reverse=True)

    doc = api.c.repository.get(rid(api))
    doc["enrichment"]["needsReview"] = True
    api.c.repository.upsert(doc)
    status, body = call(api, "GET", "/api/manage/minicodes", needsReview="true")
    assert [i["id"] for i in body["items"]] == [doc["id"]] and body["counts"]["needsReview"] == 1
    assert body["items"][0]["reviewReasons"] == ["low confidence or invalid LLM output"]
    assert call(api, "GET", "/api/manage/minicodes", needsReview="false")[1]["count"] == 6

    assert call(api, "PATCH", f"/api/manage/minicodes/{doc['id']}", body={"hidden": True})[0] == 200
    status, body = call(api, "GET", "/api/manage/minicodes", hidden="true")
    assert [i["id"] for i in body["items"]] == [doc["id"]]
    assert call(api, "GET", "/api/manage/minicodes", q="bicep")[1]["items"][0]["id"] == doc["id"]
    assert call(api, "GET", "/api/manage/minicodes", needsReview="maybe")[0] == 400


def test_admin_list_flags_unenriched_docs(demo) -> None:  # noqa: ANN001
    api = Api(demo)
    api.c.repository.upsert({"id": "raw-1", "rawTitle": "Minicode_ new upload", "date": "2026-01-01"})
    status, body = call(api, "GET", "/api/manage/minicodes", needsReview="true")
    row = next(i for i in body["items"] if i["id"] == "raw-1")
    assert row["title"] == "Minicode_ new upload" and row["reviewReasons"] == ["not enriched"]


def test_correlation_id_is_echoed_or_generated(api) -> None:  # noqa: ANN001
    resp = api.handle(ApiRequest("GET", "/api/minicodes", {}, {"X-Correlation-Id": "abc-123"}, b""))
    assert resp.headers["X-Correlation-Id"] == "abc-123"
    resp = api.handle(ApiRequest("GET", "/api/nope", {}, {"x-correlation-id": "bad value\r\nX-Evil: 1"}, b""))
    cid = resp.headers["X-Correlation-Id"]
    assert resp.status == 404 and len(cid) == 32 and resp.body["correlationId"] == cid


def test_filter_values_are_bounded(api) -> None:  # noqa: ANN001
    assert call(api, "GET", "/api/minicodes", presenter="x" * 201)[0] == 400
    assert call(api, "GET", "/api/search", q="bicep", presenter=",".join(f"p{i}" for i in range(21)))[0] == 400


def test_upstream_errors_are_mapped(api, monkeypatch) -> None:  # noqa: ANN001
    import httpx

    from minicode.ingestion.http import HttpError

    def fail(status: int):  # noqa: ANN202
        def raiser(*_: Any, **__: Any) -> None:
            raise HttpError(httpx.Response(status, request=httpx.Request("POST", "https://s.example/x?sig=secret")))
        return raiser

    monkeypatch.setattr(api.c.search_service, "search", fail(400))
    status, body = call(api, "GET", "/api/search", q="bicep")
    assert status == 400 and body["error"] == "invalid query"
    monkeypatch.setattr(api.c.search_service, "search", fail(503))
    status, body = call(api, "GET", "/api/search", q="bicep")
    assert status == 502 and "secret" not in json.dumps(body)


def test_admin_patch_limits_keywords(api) -> None:  # noqa: ANN001
    doc = rid(api)
    assert call(api, "PATCH", f"/api/manage/minicodes/{doc}", body={"keywords": ["k"] * 21})[0] == 400
    assert call(api, "PATCH", f"/api/manage/minicodes/{doc}", body={"keywords": ["x" * 101]})[0] == 400
    status, body = call(api, "PATCH", f"/api/manage/minicodes/{doc}", body={"keywords": ["bicep", " ", "bicep "]})
    assert status == 200


def test_health_is_unauthenticated(api) -> None:  # noqa: ANN001
    class Deny:
        admin_role = "Learning.Admin"

        def require(self, headers, admin=False):  # noqa: ANN001, ANN202
            raise AssertionError("health must not authenticate")

    api.c.authenticator = Deny()
    assert call(api, "GET", "/api/health") == (200, {"status": "ok"})


def test_expiry_status_in_list_detail_and_admin_filter(api) -> None:  # noqa: ANN001
    threat = rid(api, "Minicode_ Threat Modeling")
    _, body = call(api, "GET", "/api/minicodes", top="50")
    by_id = {i["id"]: i for i in body["items"]}
    assert by_id[threat]["expiryStatus"] == "expiring" and 10 <= by_id[threat]["expiresInDays"] <= 12
    assert by_id[rid(api)]["expiryStatus"] is None and by_id[rid(api)]["expiresAt"]  # bicep: ~100 days left
    assert call(api, "GET", f"/api/minicodes/{threat}")[1]["expiryStatus"] == "expiring"
    _, body = call(api, "GET", "/api/search", q="threat modeling")
    assert body["items"][0]["expiryStatus"] == "expiring"

    _, body = call(api, "GET", "/api/manage/minicodes", expiring="true")
    assert body["counts"]["expiring"] == 2 == body["count"] and body["counts"]["expiryWarningDays"] == 30
    assert body["items"][0]["id"] == threat  # soonest first
    assert call(api, "GET", "/api/manage/minicodes", expiring="false")[1]["count"] == 5
    assert call(api, "GET", "/api/manage/minicodes", expiring="soon")[0] == 400

    api.c.search_service.expiry_warning_days = 15
    assert call(api, "GET", "/api/manage/minicodes", expiring="true")[1]["count"] == 1


def test_expiry_info_statuses() -> None:
    from datetime import UTC, datetime

    from minicode.search.service import expiry_info

    now = datetime(2026, 1, 1, tzinfo=UTC)
    assert expiry_info(None, now, 30)["expiryStatus"] is None
    assert expiry_info("2025-12-31T00:00:00Z", now, 30)["expiryStatus"] == "expired"
    assert expiry_info("2026-01-20T00:00:00+00:00", now, 30) == {"expiresAt": "2026-01-20T00:00:00Z",
                                                                 "expiryStatus": "expiring", "expiresInDays": 19}
    assert expiry_info("2026-03-01T00:00:00Z", now, 30)["expiryStatus"] is None
