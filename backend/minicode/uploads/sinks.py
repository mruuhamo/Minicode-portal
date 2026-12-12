"""Where uploaded minicode videos go.

* `GraphVideoSink`  (real): a Graph upload session into the "Minicode uploads" folder of the minicode site's
  document library. The SPA sends 3.2 MB chunks to the API, which forwards each one to the session's
  pre-authenticated uploadUrl; this avoids the Functions request size limit and Graph CORS, and
  needs the Sites.Selected `write` grant.
* `LocalVideoSink` (mock/local): a file in a local media folder (by default the frontend's gitignored
  public/local-media/, which the Vite dev server serves with range requests to the HTML5 player).

The minicode id of an upload is its drive item id, the same key the ingestion pipeline uses, so the
delta sync recognises the file as the saved upload instead of ingesting a duplicate.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Protocol
from urllib.parse import quote

from minicode.ingestion.graph import ITEM_SELECT, GraphClient
from minicode.ingestion.http import HttpError

log = logging.getLogger(__name__)
VIDEO_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}
CHUNK_MULTIPLE = 320 * 1024  # Graph upload sessions need chunks in multiples of 320 KiB (except the last)


@dataclass
class UploadedVideo:
    item_id: str
    file_name: str
    size: int
    etag: str | None = None
    web_url: str | None = None
    list_item_unique_id: str | None = None
    folder: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class VideoSink(Protocol):
    name: str

    def start(self, draft_id: str, file_name: str, size: int, content_type: str) -> dict[str, Any]: ...

    def write(self, session: dict[str, Any], start: int, data: bytes, total: int) -> UploadedVideo | None: ...

    def abort(self, session: dict[str, Any]) -> None: ...

    def delete(self, item_id: str) -> None: ...

    def download_url(self, item_id: str) -> str: ...


def safe_file_name(name: str) -> str:
    stem = PurePosixPath(name.replace("\\", "/")).name
    stem = re.sub(r'[\x00-\x1f"*:<>?/\\|#%]', "_", stem).strip(" .")
    return stem[:180] or "minicode.mp4"


class LocalVideoSink:
    name = "local"

    def __init__(self, media_dir: Path) -> None:
        self.media_dir = Path(media_dir)

    @staticmethod
    def item_id(draft_id: str) -> str:
        return "01UPLOAD" + draft_id.replace("-", "").upper()[:18]

    def _file(self, item_id: str, partial: bool = False) -> Path:
        if not re.fullmatch(r"[A-Z0-9]{1,64}", item_id):
            raise ValueError("invalid item id")
        # always .mp4: the local demo player URL pattern is /local-media/{id}.mp4 (browsers sniff webm/mov content)
        return self.media_dir / f"{item_id}.mp4{'.part' if partial else ''}"

    def start(self, draft_id: str, file_name: str, size: int, content_type: str) -> dict[str, Any]:
        item_id = self.item_id(draft_id)
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self._file(item_id, partial=True).write_bytes(b"")
        return {"kind": self.name, "itemId": item_id, "fileName": safe_file_name(file_name)}

    def write(self, session: dict[str, Any], start: int, data: bytes, total: int) -> UploadedVideo | None:
        part = self._file(session["itemId"], partial=True)
        if not part.exists() or part.stat().st_size != start:
            raise ValueError("upload out of sequence")
        with part.open("ab") as f:
            f.write(data)
        if start + len(data) < total:
            return None
        target = self._file(session["itemId"])
        part.replace(target)
        st = target.stat()
        etag = hashlib.sha256(f"{session['itemId']}:{st.st_size}:{st.st_mtime_ns}".encode()).hexdigest()[:16]
        return UploadedVideo(session["itemId"], session["fileName"], st.st_size, etag=f"local-{etag}", folder="local-media")

    def abort(self, session: dict[str, Any]) -> None:
        self._file(session["itemId"], partial=True).unlink(missing_ok=True)

    def delete(self, item_id: str) -> None:
        self._file(item_id).unlink(missing_ok=True)
        self._file(item_id, partial=True).unlink(missing_ok=True)

    def download_url(self, item_id: str) -> str:
        return self._file(item_id).resolve().as_uri()


class GraphVideoSink:
    name = "graph"

    def __init__(self, client: GraphClient, drive_id: Callable[[], str], folder: str = "Minicode uploads") -> None:
        self.client = client
        self._drive_id = drive_id
        self.folder = folder.strip("/")

    @property
    def drive_id(self) -> str:
        return self._drive_id()

    def start(self, draft_id: str, file_name: str, size: int, content_type: str) -> dict[str, Any]:
        name = safe_file_name(file_name)
        path = quote(f"{self.folder}/{name}", safe="/")
        body = {"item": {"@microsoft.graph.conflictBehavior": "rename", "name": name}}
        data = self.client.request("POST", f"/drives/{self.drive_id}/root:/{path}:/createUploadSession", json=body).json()
        return {"kind": self.name, "uploadUrl": data["uploadUrl"], "expires": data.get("expirationDateTime"), "fileName": name}

    def write(self, session: dict[str, Any], start: int, data: bytes, total: int) -> UploadedVideo | None:
        end = start + len(data) - 1
        # uploadUrl is pre-authenticated: sending the Graph bearer token to it is not allowed
        r = self.client.request("PUT", session["uploadUrl"], auth=False, content=data,
                                headers={"Content-Range": f"bytes {start}-{end}/{total}", "Content-Length": str(len(data))})
        if r.status_code not in (200, 201):
            return None
        item_id = r.json()["id"]
        item = self.client.get_json(f"/drives/{self.drive_id}/items/{item_id}", params={"$select": ITEM_SELECT})
        return UploadedVideo(
            item_id=item["id"],
            file_name=item.get("name") or session["fileName"],
            size=item.get("size") or total,
            etag=item.get("cTag") or item.get("eTag"),
            web_url=item.get("webUrl"),
            list_item_unique_id=(item.get("sharepointIds") or {}).get("listItemUniqueId"),
            folder=self.folder,
        )

    def abort(self, session: dict[str, Any]) -> None:
        try:
            self.client.request("DELETE", session["uploadUrl"], auth=False)
        except HttpError as e:  # the session also expires on its own
            log.warning("could not cancel upload session: %s", e)

    def delete(self, item_id: str) -> None:
        try:
            self.client.request("DELETE", f"/drives/{self.drive_id}/items/{item_id}")
        except HttpError as e:
            if e.status_code != 404:
                raise

    def download_url(self, item_id: str) -> str:
        item = self.client.get_json(f"/drives/{self.drive_id}/items/{item_id}")
        url = item.get("@microsoft.graph.downloadUrl")
        if not url:
            raise RuntimeError(f"no downloadUrl for {item_id}")
        return url
