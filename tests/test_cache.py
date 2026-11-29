import os

import portalocker

from manager import cache


def _entry(root, rel, payload=b"x" * 100):
    d = os.path.join(root, rel)
    os.makedirs(os.path.join(d, "blocks"), exist_ok=True)
    open(os.path.join(d, "meta.bin"), "wb").write(b"OLAH")
    open(os.path.join(d, "meta.lock"), "wb").close()
    open(os.path.join(d, "blocks", "block_0.bin"), "wb").write(payload)
    return d


def test_list_and_delete(tmp_path):
    root = str(tmp_path)
    _entry(root, "files/models/acme/demo/resolve/sha/model.bin")
    api = os.path.join(root, "api/models/acme/demo")
    os.makedirs(api)
    open(os.path.join(api, "meta_get.json"), "w").write("{}")
    # the manager state dir must not show up as a repo
    os.makedirs(os.path.join(root, ".olah-cache-manager"))
    open(os.path.join(root, ".olah-cache-manager", "state.db"), "wb").write(b"x")

    repos = cache.list_repos(root)
    assert [(r["type"], r["org"], r["repo"], r["entries"]) for r in repos] == [("models", "acme", "demo", 1)]

    freed, skipped = cache.delete_repo(root, "models", "acme", "demo")
    assert skipped == 0 and freed > 100
    assert not cache.repo_exists(root, "models", "acme", "demo")
    assert os.path.exists(os.path.join(root, ".olah-cache-manager", "state.db"))


def test_busy_entry_is_skipped(tmp_path):
    root = str(tmp_path)
    busy = _entry(root, "files/models/acme/demo/resolve/sha/busy.bin")
    _entry(root, "files/models/acme/demo/resolve/sha/idle.bin")
    with open(os.path.join(busy, "meta.lock"), "a+") as fh:
        portalocker.lock(fh, portalocker.LOCK_SH)
        freed, skipped = cache.delete_repo(root, "models", "acme", "demo")
    assert skipped == 1
    assert os.path.exists(os.path.join(busy, "meta.bin"))
    assert not os.path.exists(os.path.join(root, "files/models/acme/demo/resolve/sha/idle.bin"))


def test_valid_key():
    assert cache.valid_key("models", "a", "b")
    assert not cache.valid_key("other", "a", "b")
    assert not cache.valid_key("models", "..", "b")
    assert not cache.valid_key("models", "a", "b/c")


OLD = "a" * 40
NEW = "b" * 40


def _revision(root, name, sha, last_modified, envelope=True, gz=False):
    """Write ``api/.../revision/<name>/meta_get.json`` like olah does."""
    import gzip
    import json

    d = os.path.join(root, "api/models/acme/demo/revision", name)
    os.makedirs(d, exist_ok=True)
    body = json.dumps({"sha": sha, "lastModified": last_modified}).encode()
    path = os.path.join(d, "meta_get.json")
    if not envelope:
        open(path, "wb").write(body)
        return d
    headers = {"content-encoding": "gzip"} if gz else {}
    open(path, "w").write(json.dumps({"status_code": 200, "headers": headers, "cached_at": 0}))
    open(path + ".body", "wb").write(gzip.compress(body) if gz else body)
    return d


def _two_revisions(root):
    _entry(root, f"files/models/acme/demo/resolve/{OLD}/model.bin", b"o" * 1000)
    _entry(root, f"files/models/acme/demo/resolve/{NEW}/model.bin", b"n" * 2000)
    _entry(root, f"files/models/acme/demo/resolve/{NEW}/config.json", b"c" * 10)
    _revision(root, OLD, OLD, "2024-01-01T00:00:00.000Z")
    _revision(root, NEW, NEW, "2024-06-01T12:00:00.000Z", gz=True)
    _revision(root, "main", NEW, "2024-06-01T12:00:00.000Z", envelope=False)
    tree = os.path.join(root, f"api/models/acme/demo/tree/{OLD}")
    os.makedirs(tree)
    open(os.path.join(tree, "tree_get.json"), "w").write("{}")
    open(os.path.join(root, "api/models/acme/demo/repo_get.json"), "w").write("{}")


def test_list_revisions(tmp_path):
    root = str(tmp_path)
    _two_revisions(root)
    [repo] = cache.list_repos(root)
    assert repo["refs"] == {"main": NEW}
    revs = repo["revisions"]
    assert [r["sha"] for r in revs] == [NEW, OLD]  # newest commit first
    new, old = revs
    assert new["refs"] == ["main"] and old["refs"] == []
    assert new["files"] >= 6 and new["entries"] == 2
    assert old["entries"] == 1
    assert new["date"] == 1717243200.0
    assert old["date"] == 1704067200.0
    # the repo total still includes everything, revisions included
    assert repo["size"] >= sum(r["size"] for r in revs)


def test_metadata_only_revision_is_not_listed(tmp_path):
    root = str(tmp_path)
    _two_revisions(root)
    _revision(root, "c" * 40, "c" * 40, "2025-01-01T00:00:00Z")
    [repo] = cache.list_repos(root)
    assert [r["sha"] for r in repo["revisions"]] == [NEW, OLD]


def test_delete_old_revision(tmp_path):
    root = str(tmp_path)
    _two_revisions(root)
    freed, skipped = cache.delete_revisions(root, "models", "acme", "demo", [OLD])
    assert skipped == 0 and freed > 1000
    base = os.path.join(root, "files/models/acme/demo/resolve")
    assert os.listdir(base) == [NEW]
    api = os.path.join(root, "api/models/acme/demo")
    assert sorted(os.listdir(os.path.join(api, "revision"))) == [NEW, "main"]
    assert not os.path.exists(os.path.join(api, "tree"))  # emptied and pruned
    [repo] = cache.list_repos(root)
    assert [r["sha"] for r in repo["revisions"]] == [NEW]


def test_delete_revision_drops_ref_alias(tmp_path):
    root = str(tmp_path)
    _two_revisions(root)
    cache.delete_revisions(root, "models", "acme", "demo", [NEW])
    api = os.path.join(root, "api/models/acme/demo")
    assert os.listdir(os.path.join(api, "revision")) == [OLD]
    assert os.path.exists(os.path.join(api, "repo_get.json"))
    [repo] = cache.list_repos(root)
    assert repo["refs"] == {}
    assert [r["sha"] for r in repo["revisions"]] == [OLD]


def test_delete_last_revision_prunes_files_tree(tmp_path):
    root = str(tmp_path)
    _two_revisions(root)
    cache.delete_revisions(root, "models", "acme", "demo", [OLD, NEW])
    assert not os.path.exists(os.path.join(root, "files/models/acme/demo"))
    assert cache.repo_exists(root, "models", "acme", "demo")  # repo_get.json stays


def test_busy_revision_entry_is_kept(tmp_path):
    root = str(tmp_path)
    _two_revisions(root)
    busy = os.path.join(root, f"files/models/acme/demo/resolve/{OLD}/model.bin")
    with open(os.path.join(busy, "meta.lock"), "a+") as fh:
        portalocker.lock(fh, portalocker.LOCK_SH)
        _freed, skipped = cache.delete_revisions(root, "models", "acme", "demo", [OLD])
    assert skipped == 1
    assert os.path.exists(os.path.join(busy, "meta.bin"))


def test_delete_ignores_invalid_shas(tmp_path):
    root = str(tmp_path)
    _two_revisions(root)
    freed, _ = cache.delete_revisions(root, "models", "acme", "demo", ["main", "..", "../" + OLD])
    assert freed == 0
    assert sorted(os.listdir(os.path.join(root, "files/models/acme/demo/resolve"))) == [OLD, NEW]
