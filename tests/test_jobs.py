import asyncio
import time

import pytest

from manager.jobs import DownloadManager, Store
from manager.olah_client import OlahClient

from .conftest import FakeOlah, make_settings

pytestmark = pytest.mark.asyncio


async def _manager(settings, olah: FakeOlah):
    client = OlahClient(settings.olah_url, settings.hf_token, settings.stall_timeout,
                        transport=olah.transport())
    mgr = DownloadManager(settings, client, Store(settings.state_path))
    await mgr.start()
    return mgr


async def _wait(job, statuses=("done", "partial", "failed", "cancelled", "paused"), timeout=10):
    end = time.monotonic() + timeout
    while job.status not in statuses:
        if time.monotonic() > end:
            raise AssertionError(f"job stuck in {job.status}: {job.error}")
        await asyncio.sleep(0.01)


def _full():
    return {"files": None, "include": [], "exclude": []}


async def test_whole_repo(tmp_path, fake_files):
    s = make_settings(tmp_path)
    olah = FakeOlah(fake_files)
    mgr = await _manager(s, olah)
    job = mgr.create("models", "acme", "demo", "main", _full())
    await _wait(job)
    assert job.status == "done", job.error
    assert job.sha is not None
    assert {p: f.done for p, f in job.files.items()} == {p: len(b) for p, b in fake_files.items()}
    # files are requested by the pinned commit sha, models without a type prefix
    paths = [r.url.path for r in olah.requests if "/resolve/" in r.url.path]
    assert all(p.startswith(f"/acme/demo/resolve/{job.sha}/") for p in paths)
    await mgr.stop()


async def test_dataset_url_prefix_and_token(tmp_path, fake_files):
    s = make_settings(tmp_path, hf_token="hf_secret")
    olah = FakeOlah(fake_files)
    mgr = await _manager(s, olah)
    job = mgr.create("datasets", "acme", "ds", "main",
                     {"files": ["config.json"], "include": [], "exclude": []})
    await _wait(job)
    assert job.status == "done"
    assert list(job.files) == ["config.json"]
    assert any(r.url.path.startswith("/datasets/acme/ds/resolve/") for r in olah.requests)
    assert all(r.headers["authorization"] == "Bearer hf_secret" for r in olah.requests)
    await mgr.stop()


async def test_retry_and_range_resume(tmp_path, fake_files):
    s = make_settings(tmp_path)
    olah = FakeOlah(fake_files)
    olah.faults["model.safetensors"] = [("status", 503), ("cut", 1000), ("stall", 3000)]
    mgr = await _manager(s, olah)
    job = mgr.create("models", "acme", "demo", "main",
                     {"files": ["model.safetensors"], "include": [], "exclude": []})
    await _wait(job)
    assert job.status == "done", job.error
    f = job.files["model.safetensors"]
    assert f.done == len(fake_files["model.safetensors"])
    ranges = [r.headers.get("range") for r in olah.requests if "/resolve/" in r.url.path]
    assert ranges == [None, None, "bytes=1000-", "bytes=4000-"]
    await mgr.stop()


async def test_ignored_range_restarts_count(tmp_path, fake_files):
    s = make_settings(tmp_path)
    olah = FakeOlah(fake_files)
    olah.faults["model.safetensors"] = [("cut", 500), ("ignore_range", None)]
    mgr = await _manager(s, olah)
    job = mgr.create("models", "acme", "demo", "main",
                     {"files": ["model.safetensors"], "include": [], "exclude": []})
    await _wait(job)
    assert job.status == "done"
    assert job.files["model.safetensors"].done == len(fake_files["model.safetensors"])
    await mgr.stop()


async def test_retry_limit_then_partial_then_retry_failed(tmp_path, fake_files):
    s = make_settings(tmp_path, max_retries=2)
    olah = FakeOlah(fake_files)
    olah.faults["config.json"] = [("status", 503)] * 3
    mgr = await _manager(s, olah)
    job = mgr.create("models", "acme", "demo", "main", _full())
    await _wait(job)
    assert job.status == "partial"
    f = job.files["config.json"]
    assert f.status == "failed" and f.attempts == 3 and "503" in f.error
    mgr.retry(job)
    await _wait(job, ("done", "partial", "failed"))
    assert job.status == "done"
    await mgr.stop()


async def test_non_retryable(tmp_path, fake_files):
    s = make_settings(tmp_path)
    olah = FakeOlah(fake_files)
    olah.faults["config.json"] = [("status", 403)]
    mgr = await _manager(s, olah)
    job = mgr.create("models", "acme", "demo", "main",
                     {"files": ["config.json", "nope.bin"], "include": [], "exclude": []})
    await _wait(job)
    assert job.status == "failed"
    assert job.files["config.json"].attempts == 1 and "403" in job.files["config.json"].error
    assert "not in" in job.files["nope.bin"].error
    await mgr.stop()


async def test_resolve_failure(tmp_path, fake_files):
    s = make_settings(tmp_path)
    olah = FakeOlah(fake_files)
    olah.revision_status = 404
    mgr = await _manager(s, olah)
    job = mgr.create("models", "acme", "missing", "main", _full())
    await _wait(job)
    assert job.status == "failed" and "404" in job.error
    await mgr.stop()


async def test_pause_resume_cancel(tmp_path, fake_files):
    s = make_settings(tmp_path, file_concurrency=1)
    olah = FakeOlah(fake_files)
    gate = asyncio.Event()
    orig = olah.handle

    async def slow(request):
        if "/resolve/" in request.url.path:
            await gate.wait()
        return await orig(request)

    olah.handle = slow
    mgr = await _manager(s, olah)
    job = mgr.create("models", "acme", "demo", "main", _full())
    await _wait(job, ("running",))
    mgr.pause(job)
    await _wait(job, ("paused",))
    assert all(f.status == "pending" for f in job.files.values())
    gate.set()
    mgr.resume(job)
    await _wait(job, ("done",))
    second = mgr.create("models", "acme", "demo", "main", _full())
    mgr.cancel(second) if second.status == "queued" else None
    await _wait(second, ("cancelled", "done"))
    await mgr.stop()


async def test_resume_after_restart(tmp_path, fake_files):
    s = make_settings(tmp_path)
    olah = FakeOlah(fake_files)
    gate = asyncio.Event()
    orig = olah.handle

    async def hold(request):
        if request.url.path.endswith("model.safetensors") and not gate.is_set():
            await gate.wait()
        return await orig(request)

    olah.handle = hold
    mgr = await _manager(s, olah)
    job = mgr.create("models", "acme", "demo", "main", _full())
    end = time.monotonic() + 5
    while job.files.get("config.json") is None or job.files["config.json"].status != "done":
        assert time.monotonic() < end
        await asyncio.sleep(0.01)
    await mgr.stop()  # simulated restart mid-job
    gate.set()

    olah2 = FakeOlah(fake_files)
    mgr2 = await _manager(s, olah2)
    job2 = mgr2.jobs[job.id]
    await _wait(job2)
    assert job2.status == "done"
    fetched = {r.url.path.rsplit("/", 1)[-1] for r in olah2.requests if "/resolve/" in r.url.path}
    assert "config.json" not in fetched  # finished files are not re-downloaded
    await mgr2.stop()


async def test_events(tmp_path, fake_files):
    s = make_settings(tmp_path)
    olah = FakeOlah(fake_files)
    mgr = await _manager(s, olah)
    q = mgr.subscribe()
    job = mgr.create("models", "acme", "demo", "main", _full())
    await _wait(job)
    await asyncio.sleep(1.1)  # one ticker round
    seen = []
    while not q.empty():
        seen.append(q.get_nowait())
    statuses = [e["job"]["status"] for e in seen if e["type"] == "job"]
    assert "running" in statuses and statuses[-1] == "done"
    assert any(e["type"] == "cache_changed" for e in seen)
    await mgr.stop()
