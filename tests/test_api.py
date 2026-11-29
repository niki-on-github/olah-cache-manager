import os

import httpx
import pytest

from manager.main import create_app
from tests.conftest import make_settings
from tests.test_cache import NEW, OLD, _two_revisions


@pytest.fixture
async def client(tmp_path):
    settings = make_settings(tmp_path)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            c.app = app
            c.root = settings.repos_path
            yield c


async def test_repos_lists_revisions(client):
    _two_revisions(client.root)
    data = (await client.get("/api/repos")).json()
    [repo] = data["repos"]
    assert [r["sha"] for r in repo["revisions"]] == [NEW, OLD]


async def test_delete_revision(client):
    _two_revisions(client.root)
    res = await client.post("/api/delete", json={
        "rtype": "models", "org": "acme", "repo": "demo", "revisions": [OLD],
    })
    assert res.status_code == 200, res.text
    assert res.json()["revisions"] == [OLD] and res.json()["freed"] > 0
    resolve = os.path.join(client.root, "files/models/acme/demo/resolve")
    assert os.listdir(resolve) == [NEW]


@pytest.mark.parametrize("revs", [[], ["main"], ["A" * 40], ["a" * 39]])
async def test_delete_revision_validation(client, revs):
    _two_revisions(client.root)
    res = await client.post("/api/delete", json={
        "rtype": "models", "org": "acme", "repo": "demo", "revisions": revs,
    })
    assert res.status_code == 400


async def test_delete_revision_with_active_job(client):
    _two_revisions(client.root)
    mgr = client.app.state.manager
    await mgr.stop()  # keep the job queued
    job = mgr.create("models", "acme", "demo", "main", {"files": None, "include": [], "exclude": []})
    job.sha = OLD
    res = await client.post("/api/delete", json={
        "rtype": "models", "org": "acme", "repo": "demo", "revisions": [OLD],
    })
    assert res.status_code == 409
