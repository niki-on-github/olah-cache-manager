"""List and evict repos in the olah cache tree.

Deletion reuses olah's own eviction primitive
(``olah.utils.disk_utils._try_evict_entry``) so it matches olah's semantics:

* whole on-disk cache *entries* (directories containing ``meta.bin``) are removed
  -- never individual ``blocks/block_*.bin`` files, which would leave ``meta.bin``
  and ``chunks.crc`` pointing at missing blocks (a corrupt entry);
* each entry is removed only after taking a non-blocking exclusive lock on its
  ``meta.lock``, so an entry olah is currently opening/creating/resizing is
  skipped rather than corrupted;
* loose cached API responses (``*.json`` plus their ``*.json.body`` sidecar) are
  removed together.

olah stores data in two per-repo trees under ``repos-path``:

* ``api/{models,datasets,spaces}/<org>/<repo>``  -- cached API metadata (small);
* ``files/{models,datasets,spaces}/<org>/<repo>`` -- the file/block cache (the bulk).
"""

from __future__ import annotations

import os
import shutil
from typing import Dict, List, Tuple

from olah.utils.disk_utils import _try_evict_entry

REPO_TYPES = ("models", "datasets", "spaces")
REPO_TREES = ("api", "files")

Key = Tuple[str, str, str]


def _scan_dir(path: str) -> Tuple[int, float, int, int]:
    """(size, last_access_mtime, entry_count, file_count) for a directory tree.

    ``last_access`` is the newest mtime of any file. olah bumps the ``meta.lock``
    mtime of a cache entry when it is opened (the same signal its LRU eviction
    sorts on), and touches cached API ``*.json`` files on read, so the newest
    mtime is a faithful last-access proxy for the whole repo.
    """
    size = files = entries = 0
    last = 0.0
    for dirpath, _dirnames, filenames in os.walk(path):
        if "meta.bin" in filenames:
            entries += 1
        for name in filenames:
            try:
                st = os.stat(os.path.join(dirpath, name))
            except OSError:
                continue
            size += st.st_size
            files += 1
            if st.st_mtime > last:
                last = st.st_mtime
    return size, last, entries, files


def list_repos(repos_path: str) -> List[Dict]:
    """Aggregate cached repos across the ``api`` and ``files`` trees."""
    agg: Dict[Key, Dict] = {}
    for tree in REPO_TREES:
        for rtype in REPO_TYPES:
            base = os.path.join(repos_path, tree, rtype)
            if not os.path.isdir(base):
                continue
            for org in sorted(os.listdir(base)):
                org_dir = os.path.join(base, org)
                if not os.path.isdir(org_dir):
                    continue
                for repo in sorted(os.listdir(org_dir)):
                    repo_dir = os.path.join(org_dir, repo)
                    if not os.path.isdir(repo_dir):
                        continue
                    size, last, entries, files = _scan_dir(repo_dir)
                    e = agg.setdefault(
                        (rtype, org, repo), {"size": 0, "mtime": 0.0, "entries": 0, "files": 0}
                    )
                    e["size"] += size
                    e["entries"] += entries
                    e["files"] += files
                    e["mtime"] = max(e["mtime"], last)

    repos = [
        {"type": rtype, "org": org, "repo": repo, **e}
        for (rtype, org, repo), e in agg.items()
    ]
    repos.sort(key=lambda r: r["size"], reverse=True)
    return repos


def valid_name(part: str) -> bool:
    return bool(part) and part not in (".", "..") and not any(c in part for c in "/\\\x00")


def valid_key(rtype: str, org: str, repo: str) -> bool:
    return rtype in REPO_TYPES and valid_name(org) and valid_name(repo)


def _dir_size(path: str) -> int:
    total = 0
    for dirpath, _dirnames, filenames in os.walk(path):
        for name in filenames:
            try:
                total += os.path.getsize(os.path.join(dirpath, name))
            except OSError:
                pass
    return total


def _evict_tree(repo_dir: str) -> Tuple[int, int]:
    """Evict all cache units under ``repo_dir``. Returns (freed_bytes, skipped_busy)."""
    if not os.path.isdir(repo_dir):
        return 0, 0
    freed = skipped = 0
    for dirpath, dirnames, filenames in os.walk(repo_dir, topdown=True):
        if "meta.bin" in filenames:
            size = _dir_size(dirpath)
            if _try_evict_entry(dirpath):
                freed += size
            else:
                skipped += 1
            dirnames[:] = []
            continue
        for name in filenames:
            if name.endswith(".json") or name.endswith(".body"):
                target = os.path.join(dirpath, name)
                try:
                    freed += os.path.getsize(target)
                    os.remove(target)
                except OSError:
                    pass
    # Only drop the now-empty tree when nothing was busy; a skipped entry must
    # stay in place (removing it mid-download would corrupt the in-flight cache).
    if skipped == 0:
        shutil.rmtree(repo_dir, ignore_errors=True)
    return freed, skipped


def repo_exists(repos_path: str, rtype: str, org: str, repo: str) -> bool:
    return any(
        os.path.isdir(os.path.join(repos_path, tree, rtype, org, repo)) for tree in REPO_TREES
    )


def delete_repo(repos_path: str, rtype: str, org: str, repo: str) -> Tuple[int, int]:
    freed = skipped = 0
    for tree in REPO_TREES:
        f, s = _evict_tree(os.path.join(repos_path, tree, rtype, org, repo))
        freed += f
        skipped += s
    return freed, skipped
