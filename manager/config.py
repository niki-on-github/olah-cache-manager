"""Runtime configuration, read from ``MANAGER_*`` environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

from olah.utils.disk_utils import convert_to_bytes


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int, minimum: int = 0) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return max(minimum, int(raw))


@dataclass(frozen=True)
class Settings:
    repos_path: str
    delete_enabled: bool
    olah_url: str
    hf_token: Optional[str]
    state_path: str
    download_concurrency: int
    file_concurrency: int
    max_retries: int
    backoff_base: float
    backoff_max: float
    stall_timeout: float
    cache_size_limit: Optional[int]
    static_dir: str

    @classmethod
    def from_env(cls) -> "Settings":
        repos_path = os.environ.get("MANAGER_REPOS_PATH", "/data/repos")
        # The state DB lives on the shared cache volume by default. olah's pruner
        # (collect_cache_units / evict_cache_to_limit) only ever removes dirs that
        # contain ``meta.bin`` and loose ``*.json`` files, so ``state.db`` (+ its
        # ``-wal``/``-shm`` sidecars) is counted toward the cache size but never
        # evicted. Never write ``*.json`` files into this directory.
        state_path = os.environ.get(
            "MANAGER_STATE_PATH", os.path.join(repos_path, ".olah-cache-manager", "state.db")
        )
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return cls(
            repos_path=repos_path,
            delete_enabled=_bool("MANAGER_DELETE_ENABLED", False),
            olah_url=os.environ.get("MANAGER_OLAH_URL", "http://localhost:8090").rstrip("/"),
            hf_token=os.environ.get("MANAGER_HF_TOKEN") or None,
            state_path=state_path,
            download_concurrency=_int("MANAGER_DOWNLOAD_CONCURRENCY", 1, minimum=1),
            file_concurrency=_int("MANAGER_DOWNLOAD_FILE_CONCURRENCY", 2, minimum=1),
            max_retries=_int("MANAGER_DOWNLOAD_MAX_RETRIES", 5),
            backoff_base=float(os.environ.get("MANAGER_DOWNLOAD_BACKOFF_BASE", "2")),
            backoff_max=float(os.environ.get("MANAGER_DOWNLOAD_BACKOFF_MAX", "300")),
            stall_timeout=float(os.environ.get("MANAGER_DOWNLOAD_STALL_TIMEOUT", "60")),
            # Mirror of olah's ``cache-size-limit`` (e.g. "500G"); only used to warn
            # before a download that would push olah into LRU pruning.
            cache_size_limit=convert_to_bytes(os.environ.get("MANAGER_CACHE_SIZE_LIMIT") or None),
            static_dir=os.environ.get("MANAGER_STATIC_DIR", os.path.join(here, "static")),
        )
