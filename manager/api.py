"""JSON + SSE API consumed by the Svelte frontend."""

from __future__ import annotations

import asyncio
import json
import shutil
from typing import List, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import cache
from .hfref import parse_ref, valid_file_path
from .jobs import DownloadManager, Job, JobError
from .olah_client import OlahError

router = APIRouter(prefix="/api")


def _mgr(request: Request) -> DownloadManager:
    return request.app.state.manager


def _job(request: Request, job_id: str) -> Job:
    job = _mgr(request).jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "unknown download job")
    return job


def _check_repo(rtype: str, org: str, repo: str) -> None:
    if not cache.valid_key(rtype, org, repo):
        raise HTTPException(400, "invalid repository type, org or name")


def _check_revision(revision: str) -> None:
    if not revision or len(revision) > 256 or "\x00" in revision or ".." in revision:
        raise HTTPException(400, "invalid revision")


def _disk(path: str) -> Optional[dict]:
    try:
        du = shutil.disk_usage(path)
    except OSError:
        return None
    return {"total": du.total, "used": du.used, "free": du.free}


# ---------------------------------------------------------------- info / cache


@router.get("/info")
def info(request: Request):
    s = request.app.state.settings
    return {
        "repos_path": s.repos_path,
        "olah_url": s.olah_url,
        "delete_enabled": s.delete_enabled,
        "hf_token": bool(s.hf_token),
        "cache_size_limit": s.cache_size_limit,
        "download": {
            "concurrency": s.download_concurrency,
            "file_concurrency": s.file_concurrency,
            "max_retries": s.max_retries,
            "backoff_max": s.backoff_max,
            "stall_timeout": s.stall_timeout,
        },
        "disk": _disk(s.repos_path),
    }


@router.get("/repos")
def repos(request: Request):
    s = request.app.state.settings
    items = cache.list_repos(s.repos_path)
    return {
        "repos": items,
        "total": sum(r["size"] for r in items),
        "disk": _disk(s.repos_path),
        "cache_size_limit": s.cache_size_limit,
    }


class DeleteRequest(BaseModel):
    rtype: str
    org: str
    repo: str
    revisions: Optional[List[str]] = Field(
        default=None, description="commit SHAs to evict; null = the whole repo"
    )


# Jobs in these states may still write into their pinned revision.
_FINISHED = {"done", "partial", "failed", "cancelled"}


@router.post("/delete")
def delete(body: DeleteRequest, request: Request):
    s = request.app.state.settings
    if not s.delete_enabled:
        raise HTTPException(403, "deletion disabled (set MANAGER_DELETE_ENABLED=true)")
    _check_repo(body.rtype, body.org, body.repo)
    if not cache.repo_exists(s.repos_path, body.rtype, body.org, body.repo):
        raise HTTPException(404, "repository is not cached")
    name = f"{body.org}/{body.repo}"
    if body.revisions is None:
        freed, skipped = cache.delete_repo(s.repos_path, body.rtype, body.org, body.repo)
        return {"ok": True, "repo": name, "freed": freed, "skipped_busy": skipped}

    shas = list(dict.fromkeys(body.revisions))
    if not shas:
        raise HTTPException(400, "no revisions selected")
    bad = [r for r in shas if not cache.valid_sha(r)]
    if bad:
        raise HTTPException(400, f"invalid revision (expected a 40-char commit SHA): {bad[0]}")
    busy = [
        j for j in _mgr(request).jobs.values()
        if j.status not in _FINISHED and j.sha in shas
        and (j.rtype, j.org, j.repo) == (body.rtype, body.org, body.repo)
    ]
    if busy:
        raise HTTPException(
            409, f"revision {busy[0].sha[:10]} has an active download job; cancel it first"
        )
    freed, skipped = cache.delete_revisions(s.repos_path, body.rtype, body.org, body.repo, shas)
    return {"ok": True, "repo": name, "revisions": shas, "freed": freed, "skipped_busy": skipped}


# -------------------------------------------------------------- repo lookup


class ParseRequest(BaseModel):
    ref: str


# POST with a JSON body, not a query string: the OIDC proxy in front of the
# manager was observed dropping the ``ref`` query parameter.
@router.post("/parse")
def parse(body: ParseRequest):
    try:
        return parse_ref(body.ref).as_dict()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/files")
async def files(request: Request, rtype: str, org: str, repo: str, revision: str = "main"):
    _check_repo(rtype, org, repo)
    _check_revision(revision)
    try:
        sha, items = await _mgr(request).client.list_files(rtype, org, repo, revision)
    except OlahError as exc:
        status = exc.status if exc.status in (401, 403, 404, 429) else 502
        raise HTTPException(status, str(exc)) from exc
    return {
        "sha": sha,
        "files": items,
        "total": sum(f["size"] or 0 for f in items),
        "unknown_sizes": sum(1 for f in items if f["size"] is None),
    }


# ----------------------------------------------------------------- downloads


class DownloadRequest(BaseModel):
    rtype: str = "models"
    org: str
    repo: str
    revision: str = "main"
    files: Optional[List[str]] = Field(default=None, description="null = whole repo")
    include: List[str] = []
    exclude: List[str] = []


@router.get("/downloads")
def list_downloads(request: Request):
    return {"jobs": _mgr(request).snapshot()}


@router.post("/downloads", status_code=201)
def create_download(body: DownloadRequest, request: Request):
    _check_repo(body.rtype, body.org, body.repo)
    _check_revision(body.revision)
    if body.files is not None:
        if not body.files:
            raise HTTPException(400, "no files selected")
        bad = [p for p in body.files if not valid_file_path(p)]
        if bad:
            raise HTTPException(400, f"invalid file path: {bad[0]}")
    selection = {
        "files": list(dict.fromkeys(body.files)) if body.files is not None else None,
        "include": [p.strip() for p in body.include if p.strip()],
        "exclude": [p.strip() for p in body.exclude if p.strip()],
    }
    job = _mgr(request).create(body.rtype, body.org, body.repo, body.revision, selection)
    return job.summary()


@router.post("/downloads/clear")
async def clear_downloads(request: Request):
    return {"removed": await _mgr(request).clear_finished()}


@router.get("/downloads/{job_id}")
def get_download(job_id: str, request: Request):
    job = _job(request, job_id)
    return {**job.summary(), "files": [f.as_dict() for f in job.files.values()]}


@router.post("/downloads/{job_id}/{action}")
def control_download(job_id: str, action: str, request: Request):
    mgr = _mgr(request)
    job = _job(request, job_id)
    handlers = {"pause": mgr.pause, "resume": mgr.resume, "cancel": mgr.cancel, "retry": mgr.retry}
    handler = handlers.get(action)
    if handler is None:
        raise HTTPException(404, f"unknown action: {action}")
    try:
        handler(job)
    except JobError as exc:
        raise HTTPException(409, str(exc)) from exc
    return job.summary()


@router.delete("/downloads/{job_id}")
async def delete_download(job_id: str, request: Request):
    await _mgr(request).remove(_job(request, job_id))
    return {"ok": True}


# -------------------------------------------------------------------- events


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, separators=(',', ':'))}\n\n"


@router.get("/events")
async def events(request: Request):
    mgr = _mgr(request)

    async def stream():
        q = mgr.subscribe()
        try:
            yield "retry: 3000\n\n"
            yield _sse({"type": "snapshot", "jobs": mgr.snapshot()})
            while True:
                try:
                    event = await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                if event.get("type") == "resync":
                    event = {"type": "snapshot", "jobs": mgr.snapshot()}
                yield _sse(event)
        finally:
            mgr.unsubscribe(q)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"cache-control": "no-cache", "x-accel-buffering": "no"},
    )
