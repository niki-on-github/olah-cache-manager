from __future__ import annotations

import os
import sys
from typing import Callable, Dict, List, Optional

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from manager.config import Settings  # noqa: E402

SHA = "0123456789abcdef0123456789abcdef01234567"


def make_settings(tmp_path, **over) -> Settings:
    base = dict(
        repos_path=str(tmp_path / "repos"),
        delete_enabled=True,
        olah_url="http://olah.test",
        hf_token=None,
        state_path=str(tmp_path / "repos" / ".olah-cache-manager" / "state.db"),
        download_concurrency=1,
        file_concurrency=2,
        max_retries=3,
        backoff_base=0.01,
        backoff_max=0.05,
        stall_timeout=5,
        cache_size_limit=None,
        static_dir=str(tmp_path / "static"),
    )
    base.update(over)
    os.makedirs(base["repos_path"], exist_ok=True)
    return Settings(**base)


class FakeOlah:
    """Minimal olah: revision, tree and resolve (with Range) + failure injection.

    ``faults`` maps a file path to a list of actions consumed one per request:
    ``("status", 503)``, ``("cut", nbytes)`` (close the body early),
    ``("stall", nbytes)`` (raise ReadTimeout after nbytes), ``("ignore_range", None)``.
    """

    def __init__(self, files: Dict[str, bytes], rtype: str = "models"):
        self.files = files
        self.rtype = rtype
        self.faults: Dict[str, List[tuple]] = {}
        self.requests: List[httpx.Request] = []
        self.revision_status = 200
        self.on_request: Optional[Callable[[httpx.Request], None]] = None

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.on_request:
            self.on_request(request)
        path = request.url.path
        if "/revision/" in path:
            if self.revision_status != 200:
                return httpx.Response(self.revision_status)
            return httpx.Response(200, json={
                "sha": SHA, "siblings": [{"rfilename": n} for n in self.files],
            })
        if "/tree/" in path:
            return httpx.Response(200, json=[
                {"type": "file", "path": n, "size": len(b)} for n, b in self.files.items()
            ])
        if "/resolve/" in path:
            name = path.split(f"/resolve/{SHA}/", 1)[1]
            if name not in self.files:
                return httpx.Response(404)
            data = self.files[name]
            fault = self.faults.get(name, []).pop(0) if self.faults.get(name) else (None, None)
            kind, arg = fault
            if kind == "status":
                return httpx.Response(arg, headers={"retry-after": "0"})
            start = 0
            rng = request.headers.get("range")
            if rng and kind != "ignore_range":
                start = int(rng.split("=")[1].split("-")[0])
                if start >= len(data):
                    return httpx.Response(416, headers={"content-range": f"bytes */{len(data)}"})
            body = data[start:]
            headers = {"content-length": str(len(body))}
            status = 200
            if start:
                status = 206
                headers["content-range"] = f"bytes {start}-{len(data) - 1}/{len(data)}"

            async def gen():
                if kind in ("cut", "stall"):
                    yield body[:arg]
                    if kind == "stall":
                        raise httpx.ReadTimeout("stalled", request=request)
                    raise httpx.RemoteProtocolError("peer closed", request=request)
                for i in range(0, len(body), 7):
                    yield body[i:i + 7]

            return httpx.Response(status, headers=headers, content=gen())
        return httpx.Response(404)


@pytest.fixture
def fake_files():
    return {
        "config.json": b'{"a": 1}' * 10,
        "model.safetensors": bytes(range(256)) * 40,
        "sub/dir/tokenizer.json": b"tok" * 100,
    }
