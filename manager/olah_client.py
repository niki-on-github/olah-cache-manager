"""HTTP client for the olah mirror.

The manager never writes cache data itself: it requests files from olah and
discards the bytes, so olah fills its own cache (block-level, 64 MiB blocks,
keyed by the resolved commit SHA). Range requests let a retry continue where the
previous attempt stopped; olah serves already-cached blocks from disk and only
fetches missing blocks upstream.
"""

from __future__ import annotations

import email.utils
import time
from contextlib import asynccontextmanager
from typing import AsyncIterator, Dict, List, Optional, Tuple
from urllib.parse import quote, urljoin, urlparse

import httpx

_MAX_REDIRECTS = 5


class OlahError(Exception):
    """An error talking to olah. ``retryable`` decides whether a retry makes sense."""

    def __init__(self, message: str, status: Optional[int] = None, retryable: bool = True,
                 retry_after: Optional[float] = None):
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.retry_after = retry_after


def _retry_after(resp: httpx.Response) -> Optional[float]:
    raw = resp.headers.get("retry-after")
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(raw).timestamp()
        return max(0.0, when - time.time())
    except (TypeError, ValueError):
        return None


def _error_for(resp: httpx.Response, what: str) -> OlahError:
    status = resp.status_code
    if status in (401, 403):
        msg = f"{what}: access denied ({status}) - gated/private repo? set MANAGER_HF_TOKEN"
        return OlahError(msg, status, retryable=False)
    if status == 404:
        return OlahError(f"{what}: not found (404)", status, retryable=False)
    if status == 429:
        return OlahError(f"{what}: rate limited (429)", status, retryable=True,
                         retry_after=_retry_after(resp))
    if status >= 500 or status == 408:
        return OlahError(f"{what}: upstream error ({status})", status, retryable=True,
                         retry_after=_retry_after(resp))
    return OlahError(f"{what}: unexpected status {status}", status, retryable=False)


def _repo_prefix(rtype: str) -> str:
    # HF URL layout: models have no prefix, datasets/spaces do.
    return "" if rtype == "models" else f"{rtype}/"


class OlahClient:
    def __init__(self, base_url: str, hf_token: Optional[str] = None,
                 stall_timeout: float = 60.0, transport: Optional[httpx.AsyncBaseTransport] = None):
        self.base_url = base_url.rstrip("/") + "/"
        headers = {"user-agent": "olah-cache-manager"}
        if hf_token:
            # olah forwards the client's Authorization header upstream, which is
            # what makes gated/private repos work.
            headers["authorization"] = f"Bearer {hf_token}"
        # ``read`` is the stall timeout: no bytes for that long aborts the attempt.
        timeout = httpx.Timeout(connect=30.0, read=stall_timeout, write=30.0, pool=None)
        self._client = httpx.AsyncClient(
            base_url=self.base_url, headers=headers, timeout=timeout,
            follow_redirects=False, transport=transport,
        )
        self._origin = urlparse(self.base_url)[:2]

    async def aclose(self) -> None:
        await self._client.aclose()

    def _same_origin(self, url: str) -> bool:
        p = urlparse(url)
        return not p.netloc or (p.scheme, p.netloc) == self._origin

    async def _send(self, method: str, url: str, headers: Optional[Dict[str, str]] = None,
                    stream: bool = False, params: Optional[dict] = None) -> httpx.Response:
        """Send a request, following redirects only while they stay on olah.

        olah's Xet redirect mode answers with a *relative* 302 to its own content
        route (cached). An absolute redirect elsewhere (Xet pass-through to
        xethub.hf.co, or a CDN) would bypass olah's cache entirely, so it is
        reported as a non-retryable error instead of being followed.
        """
        for _ in range(_MAX_REDIRECTS + 1):
            req = self._client.build_request(method, url, headers=headers, params=params)
            resp = await self._client.send(req, stream=stream)
            if resp.status_code not in (301, 302, 303, 307, 308):
                return resp
            location = resp.headers.get("location", "")
            await resp.aclose()
            if not location or not self._same_origin(location):
                raise OlahError(
                    "olah redirected outside the mirror (Xet pass-through?); "
                    "this file would not be cached", resp.status_code, retryable=False,
                )
            url = urljoin(str(req.url), location)
            params = None
        raise OlahError("too many redirects", retryable=False)

    async def _get_json(self, url: str, what: str, params: Optional[dict] = None):
        try:
            resp = await self._send("GET", url, params=params)
        except httpx.TransportError as exc:
            raise OlahError(f"{what}: {type(exc).__name__}: {exc}", retryable=True) from exc
        if resp.status_code != 200:
            raise _error_for(resp, what)
        try:
            return resp.json()
        except ValueError as exc:
            raise OlahError(f"{what}: invalid JSON from olah", retryable=True) from exc

    async def revision(self, rtype: str, org: str, repo: str, revision: str) -> dict:
        url = f"api/{rtype}/{quote(org)}/{quote(repo)}/revision/{quote(revision, safe='')}"
        return await self._get_json(url, f"resolve {org}/{repo}@{revision}")

    async def tree(self, rtype: str, org: str, repo: str, sha: str) -> list:
        url = f"api/{rtype}/{quote(org)}/{quote(repo)}/tree/{sha}/"
        data = await self._get_json(url, f"list {org}/{repo}", params={"recursive": "true"})
        return data if isinstance(data, list) else []

    async def list_files(self, rtype: str, org: str, repo: str,
                         revision: str) -> Tuple[str, List[Dict]]:
        """Resolve ``revision`` to a commit SHA and list every file with its size.

        ``revision``'s ``siblings`` is the authoritative file list (it is never
        paginated); the recursive ``tree`` call adds sizes. olah does not forward
        the tree pagination cursor, so on very large repos some sizes may be
        missing (``None``) and are learned when the file is downloaded.
        """
        info = await self.revision(rtype, org, repo, revision)
        sha = info.get("sha")
        if not sha:
            raise OlahError(f"resolve {org}/{repo}@{revision}: no commit sha", retryable=False)
        sizes: Dict[str, int] = {}
        try:
            for item in await self.tree(rtype, org, repo, sha):
                if item.get("type") == "file":
                    size = (item.get("lfs") or {}).get("size", item.get("size"))
                    if isinstance(size, int):
                        sizes[item["path"]] = size
        except OlahError as exc:
            if not exc.retryable:
                raise
        names = [s["rfilename"] for s in info.get("siblings") or [] if s.get("rfilename")]
        if not names:
            names = sorted(sizes)
        files = [{"path": n, "size": sizes.get(n)} for n in names]
        return sha, files

    def file_url(self, rtype: str, org: str, repo: str, sha: str, path: str) -> str:
        return (f"{_repo_prefix(rtype)}{quote(org)}/{quote(repo)}/resolve/{sha}/"
                f"{quote(path, safe='/')}")

    @asynccontextmanager
    async def stream_file(self, rtype: str, org: str, repo: str, sha: str, path: str,
                          start: int = 0) -> AsyncIterator[Tuple[int, Optional[int], AsyncIterator[bytes]]]:
        """Stream a file from ``start``. Yields ``(offset, total_size, chunks)``.

        ``offset`` is where the body actually starts: ``start`` when olah honoured
        the Range header (206), ``0`` when it sent the whole file (200).
        """
        url = self.file_url(rtype, org, repo, sha, path)
        headers = {"accept-encoding": "identity"}
        if start > 0:
            headers["range"] = f"bytes={start}-"
        what = f"download {path}"
        try:
            resp = await self._send("GET", url, headers=headers, stream=True)
        except httpx.TransportError as exc:
            raise OlahError(f"{what}: {type(exc).__name__}: {exc}", retryable=True) from exc
        try:
            if resp.status_code == 416:
                # Requested range starts at/after EOF: we already had everything.
                total = _total_from_content_range(resp.headers.get("content-range"))
                yield (start, total if total is not None else start, _empty())
                return
            if resp.status_code not in (200, 206):
                await resp.aread()
                raise _error_for(resp, what)
            if resp.status_code == 206:
                offset = start
                total = _total_from_content_range(resp.headers.get("content-range"))
            else:
                offset = 0
                total = _int_or_none(resp.headers.get("content-length"))
            # No chunk_size: buffering would lose the bytes received before a cut.
            yield offset, total, resp.aiter_raw()
        finally:
            await resp.aclose()


async def _empty() -> AsyncIterator[bytes]:
    if False:  # pragma: no cover
        yield b""


def _int_or_none(raw: Optional[str]) -> Optional[int]:
    try:
        return int(raw) if raw is not None else None
    except ValueError:
        return None


def _total_from_content_range(raw: Optional[str]) -> Optional[int]:
    # "bytes 100-199/1234" or "bytes */1234"
    if not raw or "/" not in raw:
        return None
    return _int_or_none(raw.rsplit("/", 1)[1].strip())
