"""Persistent download jobs: SQLite store, worker queue, retries and live events.

A *job* is one repo@revision plus a file selection. The worker resolves the
revision to a commit SHA (so every file comes from the same commit even if the
branch moves), lists the files, then streams each one through olah.

Reliability:

* per-file retries with exponential backoff + jitter (``Retry-After`` honoured
  on 429/5xx). The retry budget counts *consecutive* failures without progress,
  so a long download over a flaky link is not killed by many small hiccups;
* stall detection via the HTTP read timeout (no bytes for ``stall_timeout``);
* a retry resumes with ``Range: bytes=<done>-``. olah writes whole 64 MiB blocks
  (shielded against client disconnects), so at most one block is re-fetched;
* job and file progress is persisted, so queued/running jobs resume on restart.
"""

from __future__ import annotations

import asyncio
import fnmatch
import json
import logging
import os
import random
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

import httpx

from .config import Settings
from .olah_client import OlahClient, OlahError

log = logging.getLogger("manager.jobs")

ACTIVE = ("queued", "resolving", "running")
FINAL = ("done", "partial", "failed", "cancelled")
PERSIST_INTERVAL = 2.0
TICK_INTERVAL = 1.0


class JobError(Exception):
    pass


@dataclass
class FileState:
    path: str
    size: Optional[int] = None
    done: int = 0
    status: str = "pending"  # pending | downloading | retrying | done | failed
    attempts: int = 0
    error: Optional[str] = None
    next_retry_at: Optional[float] = None
    speed: float = 0.0
    _last_done: int = 0

    def as_dict(self) -> dict:
        return {
            "path": self.path, "size": self.size, "done": self.done, "status": self.status,
            "attempts": self.attempts, "error": self.error,
            "next_retry_at": self.next_retry_at, "speed": round(self.speed),
        }


@dataclass
class Job:
    id: str
    rtype: str
    org: str
    repo: str
    revision: str
    selection: dict
    status: str = "queued"
    sha: Optional[str] = None
    error: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    files: Dict[str, FileState] = field(default_factory=dict)
    # runtime only
    task: Optional[asyncio.Task] = None
    stop: Optional[str] = None  # "pause" | "cancel" while stopping
    speed: float = 0.0
    _last_done: int = 0
    dirty_files: Set[str] = field(default_factory=set)  # changed since last event
    _unsaved_files: Set[str] = field(default_factory=set)  # changed since last persist
    dirty: bool = True  # job row needs persisting
    emit: bool = True  # summary needs broadcasting

    def summary(self) -> dict:
        counts = {"total": 0, "done": 0, "failed": 0, "downloading": 0, "retrying": 0, "pending": 0}
        total_bytes = done_bytes = 0
        unknown = 0
        for f in self.files.values():
            counts["total"] += 1
            counts[f.status] = counts.get(f.status, 0) + 1
            done_bytes += f.done
            if f.size is None:
                unknown += 1
            else:
                total_bytes += f.size
        remaining = max(0, total_bytes - done_bytes)
        eta = remaining / self.speed if self.speed > 1 and self.status == "running" else None
        return {
            "id": self.id, "rtype": self.rtype, "org": self.org, "repo": self.repo,
            "revision": self.revision, "sha": self.sha, "selection": self.selection,
            "status": self.status, "error": self.error,
            "created_at": self.created_at, "updated_at": self.updated_at,
            "started_at": self.started_at, "finished_at": self.finished_at,
            "counts": counts, "total_bytes": total_bytes, "done_bytes": done_bytes,
            "unknown_sizes": unknown, "speed": round(self.speed), "eta": eta,
        }


# --------------------------------------------------------------------------- store

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, rtype TEXT NOT NULL, org TEXT NOT NULL, repo TEXT NOT NULL,
    revision TEXT NOT NULL, sha TEXT, selection TEXT NOT NULL, status TEXT NOT NULL,
    error TEXT, created_at REAL, updated_at REAL, started_at REAL, finished_at REAL
);
CREATE TABLE IF NOT EXISTS files (
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE, idx INTEGER NOT NULL,
    path TEXT NOT NULL, size INTEGER, done INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, error TEXT,
    PRIMARY KEY (job_id, path)
);
"""


class Store:
    """Tiny synchronous SQLite store; every call is a few-ms local write."""

    def __init__(self, path: str):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(_SCHEMA)

    def close(self) -> None:
        self.db.close()

    def load(self) -> List[Job]:
        jobs: Dict[str, Job] = {}
        for r in self.db.execute("SELECT * FROM jobs ORDER BY created_at"):
            jobs[r["id"]] = Job(
                id=r["id"], rtype=r["rtype"], org=r["org"], repo=r["repo"],
                revision=r["revision"], sha=r["sha"], selection=json.loads(r["selection"]),
                status=r["status"], error=r["error"], created_at=r["created_at"],
                updated_at=r["updated_at"], started_at=r["started_at"],
                finished_at=r["finished_at"], dirty=False,
            )
        for r in self.db.execute("SELECT * FROM files ORDER BY job_id, idx"):
            job = jobs.get(r["job_id"])
            if job is not None:
                job.files[r["path"]] = FileState(
                    path=r["path"], size=r["size"], done=r["done"], status=r["status"],
                    attempts=r["attempts"], error=r["error"],
                )
        return list(jobs.values())

    def save_job(self, job: Job) -> None:
        self.db.execute(
            "INSERT INTO jobs (id, rtype, org, repo, revision, sha, selection, status, error,"
            " created_at, updated_at, started_at, finished_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(id) DO UPDATE SET sha=excluded.sha, status=excluded.status,"
            " error=excluded.error, updated_at=excluded.updated_at,"
            " started_at=excluded.started_at, finished_at=excluded.finished_at",
            (job.id, job.rtype, job.org, job.repo, job.revision, job.sha,
             json.dumps(job.selection), job.status, job.error, job.created_at,
             job.updated_at, job.started_at, job.finished_at),
        )

    def save_files(self, job: Job, paths: Optional[Set[str]] = None) -> None:
        index = {p: i for i, p in enumerate(job.files)}
        targets = job.files.values() if paths is None else [job.files[p] for p in paths if p in job.files]
        self.db.execute("BEGIN")
        try:
            self.db.executemany(
                "INSERT INTO files (job_id, idx, path, size, done, status, attempts, error)"
                " VALUES (?,?,?,?,?,?,?,?)"
                " ON CONFLICT(job_id, path) DO UPDATE SET size=excluded.size, done=excluded.done,"
                " status=excluded.status, attempts=excluded.attempts, error=excluded.error",
                [(job.id, index[f.path], f.path, f.size, f.done, _persisted_status(f.status),
                  f.attempts, f.error) for f in targets],
            )
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def delete_job(self, job_id: str) -> None:
        self.db.execute("DELETE FROM jobs WHERE id=?", (job_id,))


def _persisted_status(status: str) -> str:
    # In-flight states are not meaningful after a restart.
    return "pending" if status in ("downloading", "retrying") else status


# ------------------------------------------------------------------------ manager


def select_files(files: List[dict], selection: dict) -> List[dict]:
    wanted = selection.get("files")
    include = [p for p in selection.get("include") or [] if p]
    exclude = [p for p in selection.get("exclude") or [] if p]
    if wanted:
        by_path = {f["path"]: f for f in files}
        chosen = [by_path.get(p, {"path": p, "size": None, "missing": True}) for p in wanted]
    else:
        chosen = list(files)
    if include:
        chosen = [f for f in chosen if any(_match(f["path"], p) for p in include)]
    if exclude:
        chosen = [f for f in chosen if not any(_match(f["path"], p) for p in exclude)]
    return chosen


def _match(path: str, pattern: str) -> bool:
    # fnmatch's ``*`` also matches ``/``, so ``*.safetensors`` matches nested files.
    return fnmatch.fnmatchcase(path, pattern) or fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], pattern)


class DownloadManager:
    def __init__(self, settings: Settings, client: OlahClient, store: Store):
        self.settings = settings
        self.client = client
        self.store = store
        self.jobs: Dict[str, Job] = {}
        self._queue: "asyncio.Queue[str]" = asyncio.Queue()
        self._tasks: List[asyncio.Task] = []
        self._subscribers: Set[asyncio.Queue] = set()
        self._last_persist = 0.0
        self._stopping = False

    # -- lifecycle ---------------------------------------------------------

    async def start(self) -> None:
        for job in self.store.load():
            self.jobs[job.id] = job
            if job.status in ACTIVE:
                # Interrupted by a restart: put it back in the queue.
                job.status = "queued"
                self._touch(job)
                self._queue.put_nowait(job.id)
        for _ in range(self.settings.download_concurrency):
            self._tasks.append(asyncio.create_task(self._worker()))
        self._tasks.append(asyncio.create_task(self._ticker()))
        self._persist(force=True)

    async def stop(self) -> None:
        self._stopping = True
        running = [j.task for j in self.jobs.values() if j.task]
        for t in running:
            t.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._persist(force=True)

    # -- public API ----------------------------------------------------------

    def create(self, rtype: str, org: str, repo: str, revision: str, selection: dict) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], rtype=rtype, org=org, repo=repo,
                  revision=revision, selection=selection)
        self.jobs[job.id] = job
        self.store.save_job(job)
        self._queue.put_nowait(job.id)
        self._emit_job(job)
        return job

    def pause(self, job: Job) -> None:
        if job.status == "queued":
            self._set_status(job, "paused")
        elif job.status in ("resolving", "running") and job.task:
            job.stop = "pause"
            job.task.cancel()
        else:
            raise JobError(f"cannot pause a {job.status} job")

    def resume(self, job: Job) -> None:
        if job.status != "paused":
            raise JobError(f"cannot resume a {job.status} job")
        self._requeue(job)

    def cancel(self, job: Job) -> None:
        if job.status in ("queued", "paused"):
            self._set_status(job, "cancelled", final=True)
        elif job.status in ("resolving", "running") and job.task:
            job.stop = "cancel"
            job.task.cancel()
        else:
            raise JobError(f"cannot cancel a {job.status} job")

    def retry(self, job: Job) -> None:
        """Re-queue a finished job: failed files get a fresh retry budget."""
        if job.status not in ("partial", "failed", "cancelled"):
            raise JobError(f"cannot retry a {job.status} job")
        for f in job.files.values():
            if f.status == "failed":
                f.status, f.attempts, f.error, f.next_retry_at = "pending", 0, None, None
                job.dirty_files.add(f.path)
        self._requeue(job)

    async def remove(self, job: Job) -> None:
        self.jobs.pop(job.id, None)
        if job.task:
            job.stop = "cancel"
            job.task.cancel()
            await asyncio.gather(job.task, return_exceptions=True)
        self.store.delete_job(job.id)
        self._broadcast({"type": "removed", "id": job.id})

    async def clear_finished(self) -> int:
        victims = [j for j in self.jobs.values() if j.status in ("done", "cancelled")]
        for j in victims:
            await self.remove(j)
        return len(victims)

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=2000)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    def snapshot(self) -> List[dict]:
        return [j.summary() for j in sorted(self.jobs.values(), key=lambda j: -j.created_at)]

    # -- internals -----------------------------------------------------------

    def _requeue(self, job: Job) -> None:
        job.error = None
        job.finished_at = None
        self._set_status(job, "queued")
        self._queue.put_nowait(job.id)

    def _touch(self, job: Job) -> None:
        job.updated_at = time.time()
        job.dirty = job.emit = True

    def _set_status(self, job: Job, status: str, final: bool = False) -> None:
        job.status = status
        if final:
            job.finished_at = time.time()
            job.speed = 0.0
        self._touch(job)
        if job.id in self.jobs:
            self.store.save_job(job)
            if job.dirty_files:
                self.store.save_files(job, job.dirty_files)
        self._emit_job(job)
        if final:
            self._broadcast({"type": "cache_changed"})

    def _backoff(self, attempt: int, retry_after: Optional[float]) -> float:
        if retry_after is not None:
            return min(self.settings.backoff_max, retry_after)
        delay = min(self.settings.backoff_max, self.settings.backoff_base * (2 ** (attempt - 1)))
        return delay * random.uniform(0.5, 1.0)

    async def _worker(self) -> None:
        while True:
            job_id = await self._queue.get()
            job = self.jobs.get(job_id)
            if job is None or job.status != "queued":
                continue
            job.task = asyncio.create_task(self._run(job))
            try:
                await asyncio.wait({job.task})
            finally:
                job.task = None
                job.stop = None

    async def _run(self, job: Job) -> None:
        try:
            job.started_at = job.started_at or time.time()
            if job.sha is None or not job.files:
                await self._resolve(job)
            self._set_status(job, "running")
            # Speed baselines start at the resumed position, not at 0.
            job.speed = 0.0
            job._last_done = sum(f.done for f in job.files.values())
            todo = []
            for f in job.files.values():
                f._last_done = f.done
                if f.status in ("downloading", "retrying"):
                    f.status = "pending"
                if f.status == "pending":
                    todo.append(f)
            sem = asyncio.Semaphore(self.settings.file_concurrency)

            async def one(f: FileState) -> None:
                async with sem:
                    await self._download(job, f)

            await asyncio.gather(*(one(f) for f in todo))
            failed = sum(1 for f in job.files.values() if f.status == "failed")
            if failed == 0:
                job.error = None
                self._set_status(job, "done", final=True)
            else:
                job.error = f"{failed} file(s) failed"
                done = sum(1 for f in job.files.values() if f.status == "done")
                self._set_status(job, "partial" if done else "failed", final=True)
        except asyncio.CancelledError:
            for f in job.files.values():
                if f.status in ("downloading", "retrying"):
                    f.status, f.next_retry_at, f.speed = "pending", None, 0.0
                    job.dirty_files.add(f.path)
            job.speed = 0.0
            if job.stop == "cancel":
                self._set_status(job, "cancelled", final=True)
            elif job.stop == "pause":
                self._set_status(job, "paused")
            else:  # shutdown: resume on next start
                job.status = "queued"
                self._touch(job)
        except JobError as exc:
            job.error = str(exc)
            self._set_status(job, "failed", final=True)
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("job %s crashed", job.id)
            job.error = f"internal error: {exc}"
            self._set_status(job, "failed", final=True)

    async def _resolve(self, job: Job) -> None:
        self._set_status(job, "resolving")
        attempt = 0
        while True:
            try:
                sha, files = await self.client.list_files(job.rtype, job.org, job.repo, job.revision)
                break
            except OlahError as exc:
                attempt += 1
                if not exc.retryable or attempt > self.settings.max_retries:
                    raise JobError(str(exc)) from exc
                job.error = f"{exc} - retry {attempt}/{self.settings.max_retries}"
                self._touch(job)
                self._emit_job(job)
                await asyncio.sleep(self._backoff(attempt, exc.retry_after))
        chosen = select_files(files, job.selection)
        if not chosen:
            raise JobError("no files match the selection")
        job.sha = sha
        job.error = None
        job.files = {}
        for f in chosen:
            st = FileState(path=f["path"], size=f.get("size"))
            if f.get("missing"):
                st.status, st.error = "failed", f"not in {job.org}/{job.repo}@{job.revision}"
            job.files[st.path] = st
        self.store.save_job(job)
        self.store.save_files(job)
        self._emit_job(job, all_files=True)

    async def _download(self, job: Job, f: FileState) -> None:
        while True:
            f.status, f.error, f.next_retry_at = "downloading", None, None
            job.dirty_files.add(f.path)
            began = f.done
            try:
                async with self.client.stream_file(
                    job.rtype, job.org, job.repo, job.sha, f.path, start=f.done
                ) as (offset, total, chunks):
                    if total is not None:
                        f.size = total
                    if offset != f.done:  # olah ignored the Range header
                        f.done = began = offset
                    async for chunk in chunks:
                        f.done += len(chunk)
                        job.dirty_files.add(f.path)
                if f.size is not None and f.done < f.size:
                    raise OlahError(f"connection closed early at {f.done}/{f.size} bytes")
                if f.size is None:
                    f.size = f.done
                f.status, f.speed = "done", 0.0
                job.dirty_files.add(f.path)
                return
            except asyncio.CancelledError:
                raise
            except OlahError as exc:
                retryable, retry_after, msg = exc.retryable, exc.retry_after, str(exc)
            except httpx.TimeoutException:
                retryable, retry_after = True, None
                msg = f"stalled: no data for {self.settings.stall_timeout:g}s"
            except httpx.HTTPError as exc:
                retryable, retry_after = True, None
                msg = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
            if f.done > began:
                f.attempts = 0  # made progress: only count consecutive dead attempts
            f.attempts += 1
            f.error, f.speed = msg, 0.0
            job.dirty_files.add(f.path)
            if not retryable or f.attempts > self.settings.max_retries:
                f.status = "failed"
                self.store.save_files(job, {f.path})
                return
            delay = self._backoff(f.attempts, retry_after)
            f.status, f.next_retry_at = "retrying", time.time() + delay
            self.store.save_files(job, {f.path})
            await asyncio.sleep(delay)

    async def _ticker(self) -> None:
        while True:
            await asyncio.sleep(TICK_INTERVAL)
            try:
                self._tick()
            except Exception:  # pragma: no cover - keep the loop alive
                log.exception("ticker failed")

    def _tick(self) -> None:
        for job in list(self.jobs.values()):
            if job.status == "running":
                done = 0
                for f in job.files.values():
                    if f.status == "downloading":
                        f.speed = 0.7 * f.speed + 0.3 * max(0, f.done - f._last_done) / TICK_INTERVAL
                    f._last_done = f.done
                    done += f.done
                rate = max(0, done - job._last_done) / TICK_INTERVAL
                job.speed = 0.7 * job.speed + 0.3 * rate
                job._last_done = done
                job.emit = True
            if job.emit or job.dirty_files:
                self._emit_job(job)
        self._persist()

    def _persist(self, force: bool = False) -> None:
        now = time.time()
        if not force and now - self._last_persist < PERSIST_INTERVAL:
            return
        self._last_persist = now
        for job in self.jobs.values():
            # dirty_files may not have been emitted yet (e.g. at shutdown); persist
            # them too, but leave them for the next event.
            unsaved = job._unsaved_files | job.dirty_files
            if job.dirty or unsaved:
                self.store.save_job(job)
                if unsaved:
                    self.store.save_files(job, unsaved)
                    job._unsaved_files.clear()
                job.dirty = False

    def _emit_job(self, job: Job, all_files: bool = False) -> None:
        if job.id not in self.jobs:
            return
        paths = list(job.files) if all_files else list(job.dirty_files)
        job._unsaved_files.update(job.dirty_files)
        job.dirty_files.clear()
        job.emit = False
        self._broadcast({
            "type": "job", "job": job.summary(),
            "files": [job.files[p].as_dict() for p in paths if p in job.files],
        })

    def _broadcast(self, event: dict) -> None:
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                # Slow client: drop its backlog and tell it to re-fetch a snapshot.
                while not q.empty():
                    q.get_nowait()
                q.put_nowait({"type": "resync"})
