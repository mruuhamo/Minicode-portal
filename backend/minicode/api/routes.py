"""Framework-agnostic API routing shared by Azure Functions (function_app.py) and the local dev server.

GET   /api/minicodes                 ?tags=&contentType=&level=&presenter=&language=&from=&to=&top=&skip=&sort=
GET   /api/minicodes/{id}            detail + chapters (timestamps)
GET   /api/minicodes/{id}/transcript full transcript: every cue with start/end/speaker (timed=false for .txt uploads)
GET   /api/search                    ?q=&tags=&presenter=&from=&to=... facets + grouped chunk hits with timestamps
GET   /api/taxonomy                  tag ids + labels for the filter UI
GET   /api/me                        signed-in user, roles and isAdmin (drives the admin view in the SPA)
GET   /api/manage/minicodes           admin list ?needsReview=true|false&hidden=&expiring=&q=&top=&skip= (incl. hidden/unenriched)
GET   /api/manage/minicodes/{id}      admin view (LLM output, overrides, audit)
PATCH /api/manage/minicodes/{id}      title/tag/summary corrections (override LLM values; null reverts)
POST  /api/manage/enrich              {"force": bool, "ids": [...]} enrich + index
POST  /api/manage/reindex             rebuild search documents from the catalogue
POST  /api/manage/uploads             upload a minicode: create a draft (then the routes below, all on /uploads/{id})
GET   .../uploads/{id}                draft state (polls a running Speech job)       DELETE: cancel + clean up
PUT   .../uploads/{id}/video          ?fileName= raw chunk + Content-Range: bytes a-b/total (Graph upload session)
POST  .../uploads/{id}/transcript     ?fileName= raw .vtt/.docx/.txt   POST .../transcribe: Speech job on the video
POST  .../uploads/{id}/ai-summary     enrichment LLM on the attached transcript (400 without one)
POST  .../uploads/{id}/save           metadata -> catalogue (origin "upload", visible at once) + search index
Admin routes use the `manage/` prefix: Azure Functions reserves routes starting with `admin`.
Multi-valued filters accept repeated parameters or comma-separated values (OR within, AND across).
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from minicode.api.auth import AuthError, Principal
from minicode.enrichment.repository import PatchError, apply_patch, validate_patch
from minicode.ingestion.http import HttpError
from minicode.search.backend import Filters, IndexNotFound
from minicode.taxonomy import load_taxonomy
from minicode.uploads.service import UploadError

log = logging.getLogger(__name__)
MAX_TOP = 100
JSON_HEADERS = {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"}
CORRELATION_HEADER = "X-Correlation-Id"
_SAFE_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


def correlation_id(headers: Mapping[str, str]) -> str:
    """Reuses a caller-supplied id (X-Correlation-Id / x-ms-client-request-id) if it is safe, else a new one."""
    lower = {k.lower(): v for k, v in headers.items()}
    for name in ("x-correlation-id", "x-ms-client-request-id"):
        value = (lower.get(name) or "").strip()
        if _SAFE_ID.match(value):
            return value
    return uuid.uuid4().hex


@dataclass
class ApiRequest:
    method: str
    path: str  # e.g. "/api/minicodes/abc"
    params: Mapping[str, list[str]] = field(default_factory=dict)
    headers: Mapping[str, str] = field(default_factory=dict)
    body: bytes = b""

    def one(self, name: str, default: str | None = None) -> str | None:
        values = self.params.get(name) or []
        return values[0] if values and values[0] != "" else default

    def many(self, *names: str) -> list[str]:
        out: list[str] = []
        for name in names:
            for v in self.params.get(name) or []:
                out.extend(x.strip() for x in v.split(",") if x.strip())
        return list(dict.fromkeys(out))

    def json(self) -> Any:
        try:
            return json.loads(self.body or b"null")
        except json.JSONDecodeError as e:
            raise BadRequest(f"invalid JSON body: {e.msg}") from e


@dataclass
class ApiResponse:
    status: int
    body: Any
    headers: dict[str, str] = field(default_factory=lambda: dict(JSON_HEADERS))

    def json_bytes(self) -> bytes:
        return json.dumps(self.body, ensure_ascii=False, default=str).encode("utf-8")


class BadRequest(Exception):
    pass


class NotFound(Exception):
    pass


def error(status: int, message: str, **extra: Any) -> ApiResponse:
    return ApiResponse(status, {"error": message, **extra})


MAX_FILTER_VALUES = 20
MAX_FILTER_LENGTH = 200


def _bounded(values: list[str], name: str) -> list[str]:
    if len(values) > MAX_FILTER_VALUES or any(len(v) > MAX_FILTER_LENGTH for v in values):
        raise BadRequest(f"{name}: at most {MAX_FILTER_VALUES} values of up to {MAX_FILTER_LENGTH} characters")
    return values


def parse_filters(req: ApiRequest, include_hidden: bool = False) -> Filters:
    taxonomy = load_taxonomy()
    tags = _bounded(req.many("tags", "topics"), "tags")
    unknown = [t for t in tags if t not in taxonomy.topic.tag_ids()]
    if unknown:
        raise BadRequest(f"unknown tags: {', '.join(unknown)}")
    content_types = req.many("contentType", "type")
    if bad := [c for c in content_types if c not in taxonomy.content_type.tag_ids()]:
        raise BadRequest(f"unknown contentType: {', '.join(bad)}")
    try:
        levels = [int(v) for v in req.many("level")]
        return Filters(
            topics=tags, content_types=content_types, levels=levels, presenters=_bounded(req.many("presenter"), "presenter"),
            languages=_bounded(req.many("language"), "language"), date_from=req.one("from"), date_to=req.one("to"),
            include_hidden=include_hidden,
        )
    except ValueError as e:
        raise BadRequest("level must be an integer and from/to must be YYYY-MM-DD") from e


def paging(req: ApiRequest, default_top: int) -> tuple[int, int]:
    try:
        top, skip = int(req.one("top", str(default_top))), int(req.one("skip", "0"))
    except ValueError as e:
        raise BadRequest("top and skip must be integers") from e
    if not 1 <= top <= MAX_TOP or skip < 0:
        raise BadRequest(f"top must be 1-{MAX_TOP} and skip >= 0")
    return top, skip


Handler = Callable[[ApiRequest, Principal, dict[str, str]], ApiResponse]


def admin_row(doc: dict[str, Any], expiry: dict[str, Any] | None = None) -> dict[str, Any]:
    """Compact catalogue row for the admin list, including docs that are hidden or not enriched yet."""
    enrichment = doc.get("enrichment") or {}
    reasons = []
    if not enrichment:
        reasons.append("not enriched")
    elif enrichment.get("needsReview"):
        reasons.append("low confidence or invalid LLM output")
    if doc.get("enrichmentError"):
        reasons.append("enrichment error")
    return {
        "id": doc["id"],
        "title": doc.get("title") or doc.get("rawTitle"),
        "rawTitle": doc.get("rawTitle"),
        "presenter": doc.get("presenter"),
        "date": doc.get("date"),
        "topics": doc.get("topics") or [],
        "contentType": doc.get("contentType"),
        "level": doc.get("level"),
        "hidden": bool(doc.get("hidden")),
        "origin": doc.get("origin") or "teams",
        "overriddenFields": doc.get("overriddenFields") or [],
        "needsReview": bool(reasons),
        "reviewReasons": reasons,
        "enrichedAt": enrichment.get("enrichedAt"),
        "model": enrichment.get("model"),
        **(expiry or {"expiresAt": doc.get("expiresAt"), "expiryStatus": None, "expiresInDays": None}),
    }


class Api:
    """`components` is a minicode.settings.Components (or a test double with the same attributes)."""

    def __init__(self, components: Any) -> None:
        self.c = components
        self.routes: list[tuple[str, re.Pattern[str], bool, Handler]] = []
        for method, pattern, admin, handler in (
            ("GET", r"minicodes", False, self.list_minicodes),
            ("GET", r"minicodes/(?P<id>[^/]+)", False, self.get_minicode),
            ("GET", r"minicodes/(?P<id>[^/]+)/transcript", False, self.get_transcript),
            ("GET", r"search", False, self.search),
            ("GET", r"taxonomy", False, self.taxonomy),
            ("GET", r"me", False, self.me),
            ("GET", r"manage/minicodes", True, self.admin_list),
            ("GET", r"manage/minicodes/(?P<id>[^/]+)", True, self.admin_get),
            ("PATCH", r"manage/minicodes/(?P<id>[^/]+)", True, self.admin_patch),
            ("POST", r"manage/enrich", True, self.admin_enrich),
            ("POST", r"manage/reindex", True, self.admin_reindex),
            ("POST", r"manage/uploads", True, self.upload_create),
            ("GET", r"manage/uploads/(?P<id>[^/]+)", True, self.upload_get),
            ("DELETE", r"manage/uploads/(?P<id>[^/]+)", True, self.upload_cancel),
            ("PUT", r"manage/uploads/(?P<id>[^/]+)/video", True, self.upload_video),
            ("POST", r"manage/uploads/(?P<id>[^/]+)/transcript", True, self.upload_transcript),
            ("POST", r"manage/uploads/(?P<id>[^/]+)/transcribe", True, self.upload_transcribe),
            ("POST", r"manage/uploads/(?P<id>[^/]+)/ai-summary", True, self.upload_ai_summary),
            ("POST", r"manage/uploads/(?P<id>[^/]+)/save", True, self.upload_save),
        ):
            self.routes.append((method, re.compile(rf"^/?(?:api/)?{pattern}/?$"), admin, handler))

    def handle(self, req: ApiRequest) -> ApiResponse:
        cid = correlation_id(req.headers)
        resp = self._handle(req, cid)
        resp.headers[CORRELATION_HEADER] = cid
        if resp.status >= 400 and isinstance(resp.body, dict):
            resp.body.setdefault("correlationId", cid)
        return resp

    def _handle(self, req: ApiRequest, cid: str) -> ApiResponse:
        path = req.path.split("?", 1)[0]
        if req.method.upper() == "GET" and re.fullmatch(r"/?(?:api/)?health/?", path):
            return ApiResponse(200, {"status": "ok"}, dict(JSON_HEADERS))  # unauthenticated liveness probe
        matched = [(m, rx.match(path), admin, h) for m, rx, admin, h in self.routes if rx.match(path)]
        if not matched:
            return error(404, "not found")
        route = next((r for r in matched if r[0] == req.method.upper()), None)
        if route is None:
            resp = error(405, "method not allowed")
            resp.headers["Allow"] = ", ".join(sorted({r[0] for r in matched}))
            return resp
        _, match, admin, handler = route
        try:
            principal = self.c.authenticator.require(req.headers, admin=admin)
            return handler(req, principal, match.groupdict())  # type: ignore[union-attr]
        except AuthError as e:
            resp = error(e.status, e.message)
            if e.status == 401:
                resp.headers["WWW-Authenticate"] = e.www_authenticate
            return resp
        except BadRequest as e:
            return error(400, str(e))
        except UploadError as e:
            return error(e.status, str(e), **({"fields": e.fields} if e.fields else {}))
        except PatchError as e:
            return error(400, str(e))
        except NotFound as e:
            return error(404, str(e) or "not found")
        except IndexNotFound:
            return error(503, "search index not built yet - run enrichment/indexing (POST /api/manage/enrich)")
        except HttpError as e:
            if e.status_code == 400:  # e.g. AI Search rejected an over-long filter: client error, not a 500
                log.warning("backend rejected request %s %s [%s]: %s", req.method, path, cid, e)
                return error(400, "invalid query")
            log.exception("upstream error on %s %s [%s]", req.method, path, cid)
            return error(502 if e.status_code >= 500 else 500, "upstream service error")
        except Exception:  # noqa: BLE001 - never leak internals
            log.exception("unhandled API error on %s %s [%s]", req.method, path, cid)
            return error(500, "internal error")

    # --- read endpoints -------------------------------------------------------------------------

    def list_minicodes(self, req: ApiRequest, p: Principal, _: dict[str, str]) -> ApiResponse:
        top, skip = paging(req, 20)
        try:
            body = self.c.search_service.list_minicodes(parse_filters(req), top, skip, req.one("sort", "date") or "date")
        except ValueError as e:
            raise BadRequest(str(e)) from e
        return ApiResponse(200, body)

    def get_minicode(self, req: ApiRequest, p: Principal, args: dict[str, str]) -> ApiResponse:
        view = self.c.search_service.get_minicode(args["id"], admin=False)
        if view is None:
            raise NotFound(f"minicode {args['id']} not found")
        return ApiResponse(200, view)

    def get_transcript(self, req: ApiRequest, p: Principal, args: dict[str, str]) -> ApiResponse:
        body = self.c.search_service.get_transcript(args["id"], admin=False)
        if body is None:
            raise NotFound(f"minicode {args['id']} not found")
        return ApiResponse(200, body)

    def search(self, req: ApiRequest, p: Principal, _: dict[str, str]) -> ApiResponse:
        q = req.one("q", "") or ""
        if len(q) > 300:
            raise BadRequest("q must be at most 300 characters")
        top, skip = paging(req, 10)
        return ApiResponse(200, self.c.search_service.search(q, parse_filters(req), top, skip))

    def taxonomy(self, req: ApiRequest, p: Principal, _: dict[str, str]) -> ApiResponse:
        t = load_taxonomy()
        body = {dim: [{"id": tag.id, "label": tag.label} for tag in getattr(t, dim).tags]
                for dim in ("topic", "content_type", "level")}
        return ApiResponse(200, {**body, "version": t.version})

    def me(self, req: ApiRequest, p: Principal, _: dict[str, str]) -> ApiResponse:
        """Who am I + may I use the admin view. App roles live in the API access token, not the SPA ID token."""
        admin_role = self.c.authenticator.admin_role
        return ApiResponse(200, {"name": p.display, "roles": list(p.roles), "isAdmin": admin_role in p.roles,
                                 "adminRole": admin_role, "isDev": p.is_dev})

    # --- admin endpoints ------------------------------------------------------------------------

    def admin_list(self, req: ApiRequest, p: Principal, _: dict[str, str]) -> ApiResponse:
        top, skip = paging(req, 50)
        needs_review = (req.one("needsReview") or "").lower()
        if needs_review not in ("", "true", "false"):
            raise BadRequest("needsReview must be true or false")
        hidden = (req.one("hidden") or "").lower()
        if hidden not in ("", "true", "false"):
            raise BadRequest("hidden must be true or false")
        expiring = (req.one("expiring") or "").lower()
        if expiring not in ("", "true", "false"):
            raise BadRequest("expiring must be true or false")
        origin = (req.one("origin") or "").lower()
        if origin not in ("", "upload", "teams"):
            raise BadRequest("origin must be upload or teams")
        q = (req.one("q", "") or "").casefold()
        svc = self.c.search_service
        rows = [admin_row(d, svc.expiry(d.get("expiresAt"))) for d in self.c.repository.list() if d.get("status") != "deleted"]
        counts = {"total": len(rows), "needsReview": sum(r["needsReview"] for r in rows),
                  "hidden": sum(r["hidden"] for r in rows), "expiring": sum(bool(r["expiryStatus"]) for r in rows),
                  "uploaded": sum(r["origin"] == "upload" for r in rows),
                  "expiryWarningDays": svc.expiry_warning_days}
        if needs_review:
            rows = [r for r in rows if r["needsReview"] == (needs_review == "true")]
        if hidden:
            rows = [r for r in rows if r["hidden"] == (hidden == "true")]
        if expiring:
            rows = [r for r in rows if bool(r["expiryStatus"]) == (expiring == "true")]
        if origin:
            rows = [r for r in rows if r["origin"] == origin]
        if q:
            rows = [r for r in rows if q in " ".join(str(r.get(k) or "") for k in ("title", "rawTitle", "presenter")).casefold()]
        if expiring == "true":
            rows.sort(key=lambda r: (r["expiresAt"] or "", r["id"]))  # soonest first
        else:
            rows.sort(key=lambda r: (r.get("date") or "", r["id"]), reverse=True)
        return ApiResponse(200, {"count": len(rows), "counts": counts, "items": rows[skip:skip + top]})

    def admin_get(self, req: ApiRequest, p: Principal, args: dict[str, str]) -> ApiResponse:
        view = self.c.search_service.get_minicode(args["id"], admin=True)
        if view is None:
            raise NotFound(f"minicode {args['id']} not found")
        return ApiResponse(200, view)

    def admin_patch(self, req: ApiRequest, p: Principal, args: dict[str, str]) -> ApiResponse:
        doc = self.c.repository.get(args["id"])
        if doc is None or doc.get("status") == "deleted":
            raise NotFound(f"minicode {args['id']} not found")
        patch = validate_patch(req.json())
        entry = apply_patch(doc, patch, user=p.display)
        self.c.repository.upsert(doc)
        self.c.repository.add_audit(entry)
        try:
            self.c.indexer.update_metadata(doc["id"])
        except KeyError:  # index not created yet (nothing indexed); next reindex picks the change up
            log.warning("search index missing while patching %s", doc["id"])
        return ApiResponse(200, self.c.search_service.get_minicode(doc["id"], admin=True))

    def admin_enrich(self, req: ApiRequest, p: Principal, _: dict[str, str]) -> ApiResponse:
        body = req.json() or {}
        if not isinstance(body, dict):
            raise BadRequest("body must be a JSON object")
        ids = body.get("ids")
        if ids is not None and (not isinstance(ids, list) or not all(isinstance(i, str) for i in ids)):
            raise BadRequest("ids must be a list of strings")
        summary = self.c.enrichment_pipeline.run(force=bool(body.get("force")), only=ids)
        indexed = self.c.indexer.sync(summary.changed, summary.deleted)
        return ApiResponse(200, {"enrichment": summary.to_dict(), "index": indexed})

    def admin_reindex(self, req: ApiRequest, p: Principal, _: dict[str, str]) -> ApiResponse:
        return ApiResponse(200, {"index": self.c.indexer.sync()})

    # --- upload a minicode (admin) -------------------------------------------------------------------

    def upload_create(self, req: ApiRequest, p: Principal, _: dict[str, str]) -> ApiResponse:
        return ApiResponse(201, self.c.uploads.create(p.display))

    def upload_get(self, req: ApiRequest, p: Principal, args: dict[str, str]) -> ApiResponse:
        return ApiResponse(200, self.c.uploads.get(args["id"]))

    def upload_cancel(self, req: ApiRequest, p: Principal, args: dict[str, str]) -> ApiResponse:
        self.c.uploads.cancel(args["id"])
        return ApiResponse(200, {"cancelled": args["id"]})

    def upload_video(self, req: ApiRequest, p: Principal, args: dict[str, str]) -> ApiResponse:
        headers = {k.lower(): v for k, v in req.headers.items()}
        return ApiResponse(200, self.c.uploads.put_video_chunk(
            args["id"], req.one("fileName"), headers.get("content-range"), req.body, headers.get("content-type")))

    def upload_transcript(self, req: ApiRequest, p: Principal, args: dict[str, str]) -> ApiResponse:
        return ApiResponse(200, self.c.uploads.put_transcript(args["id"], req.one("fileName"), req.body))

    def upload_transcribe(self, req: ApiRequest, p: Principal, args: dict[str, str]) -> ApiResponse:
        return ApiResponse(202, self.c.uploads.transcribe(args["id"]))

    def upload_ai_summary(self, req: ApiRequest, p: Principal, args: dict[str, str]) -> ApiResponse:
        body = req.json() if req.body else {}
        if not isinstance(body, dict):
            raise BadRequest("body must be a JSON object")
        return ApiResponse(200, self.c.uploads.ai_summary(args["id"], body))

    def upload_save(self, req: ApiRequest, p: Principal, args: dict[str, str]) -> ApiResponse:
        saved = self.c.uploads.save(args["id"], req.json(), p.display)
        return ApiResponse(201, self.c.search_service.get_minicode(saved["id"], admin=True) or saved)
