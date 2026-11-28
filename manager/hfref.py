"""Parse a pasted huggingface.co URL into a repo reference."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
from urllib.parse import unquote, urlparse

from .cache import REPO_TYPES, valid_name

_TYPE_PREFIX = {"datasets": "datasets", "spaces": "spaces", "models": "models"}
_HF_HOSTS = ("huggingface.co", "www.huggingface.co", "hf.co")


@dataclass
class RepoRef:
    rtype: str
    org: str
    repo: str
    revision: Optional[str] = None
    path: Optional[str] = None

    def as_dict(self) -> dict:
        return {
            "rtype": self.rtype,
            "org": self.org,
            "repo": self.repo,
            "revision": self.revision,
            "path": self.path,
        }


def parse_ref(text: str) -> RepoRef:
    """Parse a Hugging Face URL; the repo type comes from its path.

    Accepted URL shapes (``hf.co`` and a missing ``https://`` too)::

        https://huggingface.co/<org>/<repo>
        https://huggingface.co/<org>/<repo>/tree/<rev>[/<dir>]
        https://huggingface.co/<org>/<repo>/blob/<rev>/<path>
        https://huggingface.co/<org>/<repo>/resolve/<rev>/<path>
        https://huggingface.co/datasets/<org>/<repo>/...

    Raises ``ValueError`` on anything else.
    """
    raw = (text or "").strip()
    if not raw:
        raise ValueError("empty repository reference")
    if "://" not in raw and raw.split("/", 1)[0] not in _HF_HOSTS:
        raise ValueError("paste a full URL, e.g. https://huggingface.co/<org>/<repo>")
    url = urlparse(raw if "://" in raw else "https://" + raw)
    if url.hostname not in _HF_HOSTS:
        raise ValueError(f"not a huggingface.co URL: {url.hostname}")
    parts = [unquote(p) for p in url.path.strip("/").split("/") if p]

    rtype = "models"
    if parts and parts[0] in _TYPE_PREFIX:
        rtype = _TYPE_PREFIX[parts.pop(0)]
    if rtype not in REPO_TYPES:
        raise ValueError(f"unknown repo type: {rtype}")
    if len(parts) < 2:
        raise ValueError("expected <org>/<repo>")
    org, repo, rest = parts[0], parts[1], parts[2:]
    if not (valid_name(org) and valid_name(repo)):
        raise ValueError("invalid org or repo name")

    revision = path = None
    if rest:
        kind = rest[0]
        if kind in ("tree", "blob", "resolve") and len(rest) >= 2:
            revision = rest[1]
            sub = "/".join(rest[2:]) or None
            # /tree/<rev>/<dir> is a directory, not a file; ignore it.
            path = sub if kind in ("blob", "resolve") else None
        elif kind not in ("tree", "blob", "resolve", "discussions", "commits", "settings"):
            raise ValueError(f"unrecognised URL segment: {kind}")
    return RepoRef(rtype=rtype, org=org, repo=repo, revision=revision, path=path)


def valid_file_path(path: str) -> bool:
    if not path or path.startswith("/") or "\x00" in path or "\\" in path:
        return False
    return all(seg not in ("", ".", "..") for seg in path.split("/"))
