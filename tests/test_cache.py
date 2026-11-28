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
