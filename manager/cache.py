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

Both trees are partly keyed by commit SHA, which is what makes per-revision
eviction possible:

* ``files/.../resolve/<sha>/<path>`` -- file data, always under the resolved SHA
  (olah resolves a branch before it stores a file);
* ``api/.../{revision,tree,commits,paths-info}/<sha>/`` -- per-commit metadata;
* ``api/.../revision/<branch-or-tag>/`` -- an *alias*: the cached ``revision``
  response for a ref name, whose body carries the ``sha`` it pointed at.

The cached ``revision`` responses also carry the commit's ``lastModified``, so a
revision's commit date is known without asking the Hub.
"""

from __future__ import annotations

import datetime
import gzip
import json
import os
import re
import shutil
import zlib
from typing import Dict, Iterable, List, Optional, Tuple

from olah.utils.disk_utils import _try_evict_entry

REPO_TYPES = ("models", "datasets", "spaces")
REPO_TREES = ("api", "files")

# Subdirectories of a repo dir whose children are keyed by revision.
REV_DIRS = {"files": ("resolve",), "api": ("revision", "tree", "commits", "paths-info")}

SHA_RE = re.compile(r"^[0-9a-f]{40}$")

Key = Tuple[str, str, str]


def valid_sha(sha: str) -> bool:
    return bool(SHA_RE.match(sha or ""))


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


def _stats() -> Dict:
    return {"size": 0, "mtime": 0.0, "entries": 0, "files": 0}


def _add(acc: Dict, size: int, last: float, entries: int, files: int) -> None:
    acc["size"] += size
    acc["entries"] += entries
    acc["files"] += files
    acc["mtime"] = max(acc["mtime"], last)


def _listdir(path: str) -> List[str]:
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def _load_cached_json(path: str) -> Optional[dict]:
    """Decode an olah API cache file (``meta_get.json`` and friends).

    Accepts both on-disk schemas olah uses: a plain JSON document, or a proxy
    cache envelope (``{"status_code", "headers"}``) whose body lives in a
    ``<path>.body`` sidecar (or, in legacy caches, inline as hex ``content``).
    Bodies are stored as received upstream, so they may be gzip-compressed.
    """
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return None
    body_path = path + ".body"
    if isinstance(raw, dict) and ("status_code" in raw or os.path.exists(body_path)):
        if raw.get("status_code", 200) != 200:
            return None
        try:
            if os.path.exists(body_path):
                with open(body_path, "rb") as fh:
                    content = fh.read()
            else:
                content = bytes.fromhex(raw.get("content", ""))
            if content[:2] == b"\x1f\x8b":
                content = gzip.decompress(content)
            raw = json.loads(content)
        except (OSError, ValueError, EOFError, zlib.error):
            return None
    return raw if isinstance(raw, dict) else None


def _parse_date(value) -> Optional[float]:
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.timestamp()


def _revision_meta(rev_dir: str) -> Tuple[Optional[str], Optional[float]]:
    """(sha, commit date) from a cached ``api/.../revision/<rev>/`` directory."""
    sha: Optional[str] = None
    date: Optional[float] = None
    for name in ("meta_get.json", "meta_head.json"):
        meta = _load_cached_json(os.path.join(rev_dir, name))
        if not meta:
            continue
        sha = sha or (meta.get("sha") if valid_sha(meta.get("sha") or "") else None)
        date = date or _parse_date(meta.get("lastModified"))
    return sha, date


def _read_refs(api_repo_dir: str) -> Tuple[Dict[str, str], Dict[str, float]]:
    """Ref aliases (``{"main": sha}``) and commit dates (``{sha: ts}``) for a repo."""
    refs: Dict[str, str] = {}
    dates: Dict[str, float] = {}
    rev_root = os.path.join(api_repo_dir, "revision")
    for name in _listdir(rev_root):
        sha, date = _revision_meta(os.path.join(rev_root, name))
        if valid_sha(name):
            sha = sha or name
        elif sha:
            refs[name] = sha
        if sha and date and sha not in dates:
            dates[sha] = date
    return refs, dates


def list_repos(repos_path: str) -> List[Dict]:
    """Aggregate cached repos across the ``api`` and ``files`` trees.

    Each repo carries a ``revisions`` breakdown: one item per commit SHA that has
    file data under ``files/.../resolve/<sha>``, with its own size (file data plus
    its per-commit metadata), commit date and the ref names pointing at it.
    """
    agg: Dict[Key, Dict] = {}
    for tree in REPO_TREES:
        for rtype in REPO_TYPES:
            base = os.path.join(repos_path, tree, rtype)
            if not os.path.isdir(base):
                continue
            for org in _listdir(base):
                org_dir = os.path.join(base, org)
                if not os.path.isdir(org_dir):
                    continue
                for repo in _listdir(org_dir):
                    repo_dir = os.path.join(org_dir, repo)
                    if not os.path.isdir(repo_dir):
                        continue
                    e = agg.setdefault(
                        (rtype, org, repo),
                        {**_stats(), "revs": {}, "refs": {}, "dates": {}},
                    )
                    _scan_repo_dir(tree, repo_dir, e)

    repos = []
    for (rtype, org, repo), e in agg.items():
        revs, refs, dates = e.pop("revs"), e.pop("refs"), e.pop("dates")
        by_sha: Dict[str, List[str]] = {}
        for name, sha in refs.items():
            by_sha.setdefault(sha, []).append(name)
        revisions = [
            {"sha": sha, **st, "date": dates.get(sha), "refs": sorted(by_sha.get(sha, []))}
            for sha, st in revs.items()
            if st.get("data")
        ]
        for r in revisions:
            r.pop("data", None)
        revisions.sort(key=lambda r: (r["date"] or 0, r["mtime"]), reverse=True)
        repos.append({"type": rtype, "org": org, "repo": repo, **e,
                      "revisions": revisions, "refs": refs})
    repos.sort(key=lambda r: r["size"], reverse=True)
    return repos


def _scan_repo_dir(tree: str, repo_dir: str, e: Dict) -> None:
    """Scan one repo dir in one tree, attributing SHA-keyed subdirs to revisions."""
    rev_dirs = REV_DIRS[tree]
    for child in _listdir(repo_dir):
        path = os.path.join(repo_dir, child)
        if child not in rev_dirs or not os.path.isdir(path):
            if os.path.isdir(path):
                _add(e, *_scan_dir(path))
            else:
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                _add(e, st.st_size, st.st_mtime, 0, 1)
            continue
        for rev in _listdir(path):
            stats = _scan_dir(os.path.join(path, rev))
            _add(e, *stats)
            if valid_sha(rev):
                acc = e["revs"].setdefault(rev, _stats())
                _add(acc, *stats)
                if tree == "files":
                    acc["data"] = True
    if tree == "api":
        refs, dates = _read_refs(repo_dir)
        e["refs"].update(refs)
        e["dates"].update(dates)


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


def _prune_empty(path: str, stop: str) -> None:
    """Remove ``path`` and its parents up to (and including) ``stop`` while empty."""
    stop = os.path.normpath(stop)
    path = os.path.normpath(path)
    while path.startswith(stop):
        try:
            os.rmdir(path)
        except OSError:
            return
        if path == stop:
            return
        path = os.path.dirname(path)


def delete_revisions(
    repos_path: str, rtype: str, org: str, repo: str, shas: Iterable[str]
) -> Tuple[int, int]:
    """Evict single revisions of a repo. Returns (freed_bytes, skipped_busy).

    Removes each SHA's file data (``files/.../resolve/<sha>``) entry by entry with
    olah's lock-checked eviction, its per-commit API metadata, and every cached
    ref alias (``api/.../revision/main``) that points at it, so olah resolves the
    ref again instead of handing out a SHA whose files are gone.
    """
    targets = {s for s in shas if valid_sha(s)}
    freed = skipped = 0
    roots = {tree: os.path.join(repos_path, tree, rtype, org, repo) for tree in REPO_TREES}
    for tree, root in roots.items():
        for sub in REV_DIRS[tree]:
            base = os.path.join(root, sub)
            for sha in targets:
                f, s = _evict_tree(os.path.join(base, sha))
                freed += f
                skipped += s
    rev_root = os.path.join(roots["api"], "revision")
    for name in _listdir(rev_root):
        if valid_sha(name):
            continue
        alias_sha, _ = _revision_meta(os.path.join(rev_root, name))
        if alias_sha in targets:
            f, s = _evict_tree(os.path.join(rev_root, name))
            freed += f
            skipped += s
    for tree, root in roots.items():
        for sub in REV_DIRS[tree]:
            _prune_empty(os.path.join(root, sub), root)
    return freed, skipped


def delete_repo(repos_path: str, rtype: str, org: str, repo: str) -> Tuple[int, int]:
    freed = skipped = 0
    for tree in REPO_TREES:
        f, s = _evict_tree(os.path.join(repos_path, tree, rtype, org, repo))
        freed += f
        skipped += s
    return freed, skipped
