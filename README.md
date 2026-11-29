# olah-cache-manager

A web UI to **list, delete and pre-fill** cached repositories in an
[olah](https://github.com/vtuber-plan/olah) HuggingFace mirror cache.

olah is a self-hosted HF mirror that caches repos on demand and prunes them
automatically (`cache-size-limit` + `cache-clean-strategy = LRU|FIFO|LARGE_FIRST`,
applied on an hourly size scan). It ships a read-only inventory page at `/repos`
(repo names only) and **no way to delete a specific repo on demand**. This service
fills that gap: it shows every cached repo with its size and last-access time, and
lets you evict any of them immediately so the space is free for the repos you
actually need. It also has a **download manager** that warms the cache ahead of
time: a whole repo, a filtered subset or single files, with retries, resume and
live progress.

## What it does

- Lists cached repos across both olah trees — `api/{models,datasets,spaces}/<org>/<repo>`
  (API metadata) and `files/{models,datasets,spaces}/<org>/<repo>` (the file/block
  cache, i.e. the bulk) — with **size**, **entry count**, and **last access** (the
  newest `meta.lock`/file mtime, the same signal olah's LRU eviction sorts on).
- `POST /api/delete` evicts a repo **using olah's own eviction primitives**, so the
  behaviour is identical to olah's own cleanup:
  - whole cache **entries** (dirs containing `meta.bin`) are removed — never
    individual `blocks/block_*.bin` files, which would corrupt an entry;
  - each entry is removed only after a non-blocking exclusive lock on its
    `meta.lock`; an entry olah is mid-open/create/resize on is **skipped**, not
    corrupted;
  - loose cached API responses (`*.json` + `*.json.body`) are removed too.
- **Per-revision eviction.** olah stores file data per commit
  (`files/<type>/<org>/<repo>/resolve/<sha>/…`), so after a repo gets a new commit
  the old copy stays until LRU pruning reaches it. Expand a repo to see each cached
  revision with its **commit date** (`lastModified`, read from olah's cached
  revision metadata, so no Hub request), size, last access, a **latest** badge and
  the branches/tags pointing at it (e.g. `main`). You can evict a single revision, or
  **prune** every revision except the newest and those a ref points at. Evicting a
  revision removes its file entries (lock-checked as above), its per-commit API
  metadata (`revision`, `tree`, `commits`, `paths-info`) and any cached ref alias
  pointing at it, so olah resolves that ref again. A revision with an active
  download job is refused (409).
- Deletion is **off by default** (`MANAGER_DELETE_ENABLED=false`); the UI still
  lists repos read-only until you enable it.
- **Downloads into the cache** (always on):
  - paste a `huggingface.co` URL (`/tree/<rev>`, `/blob/<rev>/<file>`,
    `/resolve/…`, `datasets/…`, `spaces/…`); the repo type comes from the URL;
  - *whole repo* (optional include/exclude globs such as `*.safetensors`),
    *select files* (file tree with sizes, glob/substring filter) or *single file*;
  - shows the total size and warns when it exceeds free disk space or would push
    the cache over `MANAGER_CACHE_SIZE_LIMIT` (i.e. trigger olah's LRU pruning);
  - live job and per-file state over Server-Sent Events: queued → resolving →
    running → done / partial / failed / cancelled, bytes, speed, ETA, attempt
    count, last error and next-retry countdown; pause, resume, cancel, retry
    failed, remove.

## How downloads work

The manager **never writes cache data itself**. It requests each file from the
olah mirror (`MANAGER_OLAH_URL`) and discards the bytes; olah fills its own cache
exactly as for any client. So the on-disk format is always olah's, and olah's
upstream/offline/auth settings apply.

- **Pinned commit.** A job first resolves the revision (e.g. `main`) to its commit
  SHA via olah's `/api/<type>/<org>/<repo>/revision/<rev>`, then requests every file
  at that SHA, so a branch moving mid-download cannot mix commits. olah keys its file
  cache by the resolved SHA (`files/<type>/<org>/<repo>/resolve/<sha>/<path>`), so
  later `resolve/main/...` requests hit the same entries.
- **File listing** uses `revision` (authoritative list) plus the recursive `tree`
  endpoint (sizes). olah does not forward the tree pagination cursor, so on very
  large repos some sizes may show as unknown until the file is downloaded.
- **Retries.** Network errors, 5xx, 408 and 429 are retried with exponential
  backoff + jitter (honouring `Retry-After`), up to `MANAGER_DOWNLOAD_MAX_RETRIES`
  *consecutive* attempts without progress. 401/403/404 fail immediately.
- **Stall detection.** No bytes for `MANAGER_DOWNLOAD_STALL_TIMEOUT` seconds aborts
  the attempt, which then counts as a retry.
- **Resume.** A retry continues with `Range: bytes=<done>-`. olah stores files in
  64 MiB blocks and finishes writing a fully-fetched block even if the client
  disconnects, so at most one block is fetched from upstream again. If olah ever
  ignores the Range header, the manager restarts the count from zero, which is still
  cheap because cached blocks are served from disk.
- **Restart-safe.** Jobs and per-file progress are persisted in SQLite. On start-up,
  jobs that were queued or running are put back in the queue; finished files are
  skipped. The state DB defaults to `<repos-path>/.olah-cache-manager/state.db`.
  olah's pruner only removes cache entries (`meta.bin` dirs) and loose `*.json` API
  responses, so the DB is counted toward the cache size but never evicted.
- **Gated/private repos.** If `MANAGER_HF_TOKEN` is set it is sent as
  `Authorization: Bearer …`; olah forwards it upstream.
- **Xet.** With olah's default config, Xet files flow through olah and are cached
  (redirects that stay on olah are followed). If olah's `xet-passthrough` is
  enabled, large Xet files are redirected to xethub.hf.co and would bypass the
  cache. The manager reports those files as failed instead of downloading them.

## Design rationale

### Why a separate image instead of patching olah

olah already has a web server (FastAPI) and a `/repos` page, so the obvious
question is "why not just add the delete button to olah itself?". There are two
ways to do that, and this repo deliberately picks a *separate image* so the
deployment can choose either without forking olah:

- **Integrated launcher (same container, same port).** Import olah's FastAPI app
  and run the manager inside it. The manager now has a lifespan (download worker,
  SQLite store) and a static UI, so this would mean wiring `manager.main.create_app`'s
  start-up into olah's app. It is possible but not provided.

  One container, one service, one ingress, no second port. But the admin UI now
  shares olah's process: a bug or a crash in it can take the mirror down, and the
  routes are reachable on olah's ingress, which **has no auth**.

- **Sidecar (separate container, same pod).** This is the recommended deployment:
  - **Blast-radius isolation** — an admin-UI bug cannot take down the mirror.
  - **Clean auth boundary** — olah's ingress is unauthenticated, so exposing a
    *delete* endpoint there would let anyone wipe the cache. The sidecar gets its
    own ingress behind authentication.
  - **No overlaying olah internals** — Renovate bumping the olah base can't
    collide with our code.
  - Independent resource limits and hardening.

  Cost: one extra container + one service/ingress.

Because both options consume the **same image**, this repo does not force the
choice — build the image here, then deploy it as a sidecar, or (if you prefer
fewer moving parts and add path-scoped auth to olah's ingress) wire it in as an
integrated launcher.

### Why the image is built `FROM xiahan2019/olah`

The delete logic must match olah's cache format (v10 entries: `meta.bin`,
`chunks.crc`, `blocks/`, plus the `meta.lock` locking convention) **exactly**.
That logic already ships inside olah as `olah.utils.disk_utils`, so building on the
olah image lets this service call the real thing instead of re-implementing it:

```python
from olah.utils.disk_utils import (
    _try_evict_entry,            # lock meta.lock LOCK_EX|LOCK_NB, then rmtree
    collect_cache_units,         # one tree walk -> sizes + entries + loose JSON
    convert_bytes_to_human_readable,
)
```

Trade-off: the image is larger than a `python-slim` build and depends on olah
internals (including the private `_try_evict_entry`). That coupling is accepted
because correctness beats image size here, and Renovate keeps the base pinned and
current. If the coupling ever bites, the alternative is a slim base with the
~130 lines of `collect_cache_units` / `_try_evict_entry` vendored in.

## Configuration

| Env var | Default | Purpose |
|---|---|---|
| `MANAGER_REPOS_PATH` | `/data/repos` | olah cache root (the mirror's `repos-path`) |
| `MANAGER_DELETE_ENABLED` | `false` | set `true` to enable `POST /api/delete` |
| `MANAGER_OLAH_URL` | `http://localhost:8090` | olah mirror base URL that downloads go through |
| `MANAGER_HF_TOKEN` | unset | optional HF token sent as `Authorization` (gated/private repos) |
| `MANAGER_STATE_PATH` | `<repos-path>/.olah-cache-manager/state.db` | SQLite job store |
| `MANAGER_CACHE_SIZE_LIMIT` | unset | mirror of olah's `cache-size-limit` (e.g. `500G`); only used for UI warnings |
| `MANAGER_DOWNLOAD_CONCURRENCY` | `1` | jobs downloading in parallel |
| `MANAGER_DOWNLOAD_FILE_CONCURRENCY` | `2` | files in parallel within one job |
| `MANAGER_DOWNLOAD_MAX_RETRIES` | `5` | consecutive failed attempts (without progress) before a file fails |
| `MANAGER_DOWNLOAD_BACKOFF_BASE` | `2` | first retry delay in seconds (doubles each attempt) |
| `MANAGER_DOWNLOAD_BACKOFF_MAX` | `300` | maximum retry delay in seconds |
| `MANAGER_DOWNLOAD_STALL_TIMEOUT` | `60` | seconds without data before an attempt is aborted |
| `MANAGER_LOG_LEVEL` | `INFO` | Python log level |

Authentication is out of scope for this app: put the route behind your ingress'
auth (see the deployment example below).

## Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/` | web UI (static Svelte build) |
| `GET` | `/healthz` | liveness/readiness JSON |
| `GET` | `/api/info` | config summary + disk usage |
| `GET` | `/api/repos` | cached repos with size/entries/last access, plus `revisions: [{sha, date, refs, size, files, entries, mtime}]` (newest first) and `refs: {name: sha}` |
| `POST` | `/api/delete` | JSON `{rtype, org, repo, revisions?: [sha, …]}` → evict the repo, or only the given commit SHAs (403 if disabled, 409 if a revision has an active download) |
| `POST` | `/api/parse` | JSON `{ref}` → parse a huggingface.co URL into `{rtype, org, repo, revision, path}` |
| `GET` | `/api/files?rtype=&org=&repo=&revision=` | resolved SHA + file list with sizes |
| `GET` | `/api/downloads` | all jobs (summaries) |
| `POST` | `/api/downloads` | JSON `{rtype, org, repo, revision, files: [..] \| null, include: [], exclude: []}` → new job |
| `GET` | `/api/downloads/{id}` | job summary + per-file state |
| `POST` | `/api/downloads/{id}/{pause\|resume\|cancel\|retry}` | job control |
| `DELETE` | `/api/downloads/{id}` | remove a job (cancels it if active) |
| `POST` | `/api/downloads/clear` | remove done and cancelled jobs |
| `GET` | `/api/events` | SSE stream: `snapshot`, `job` (summary + changed files), `removed`, `cache_changed` |

`files: null` downloads the whole repo (filtered by `include`/`exclude` globs; `*`
also matches `/`, and a pattern may match the full path or the basename).

Example, a single GGUF quant:

```sh
curl -X POST localhost:8091/api/downloads -H 'content-type: application/json' \
  -d '{"org":"bartowski","repo":"Llama-3.2-3B-Instruct-GGUF","include":["*Q4_K_M*"]}'
```

## Run locally

The image expects an olah cache tree. To try it against a throwaway tree:

```sh
docker build -t olah-cache-manager .
mkdir -p /tmp/repos/api/models/acme/demo/cache-entry
printf 'OLAH' > /tmp/repos/api/models/acme/demo/cache-entry/meta.bin
touch /tmp/repos/api/models/acme/demo/cache-entry/meta.lock
docker run --rm -p 8091:8091 -e MANAGER_DELETE_ENABLED=true \
  -v /tmp/repos:/data/repos:rw olah-cache-manager
# open http://localhost:8091
```

To try downloads too, run a real olah next to it on the same volume and share its
network namespace (just like the sidecar in a pod):

```sh
docker volume create olah-demo
docker run -d --name olah -p 8091:8091 -v olah-demo:/data/repos \
  xiahan2019/olah:0.5.6 --host 0.0.0.0 --port 8090 --repos-path /data/repos
docker run --rm --network container:olah --user 0 -v olah-demo:/data/repos \
  -e MANAGER_DELETE_ENABLED=true olah-cache-manager
```

## Development

Backend: Python / FastAPI in `manager/`, running on the olah base image (see below).
Frontend: Svelte 5 + Vite + Tailwind CSS v4 + shadcn-svelte in `frontend/`, built
to static files that FastAPI serves; there is no Node at runtime.

```sh
# backend tests: run inside the pinned olah image (needs olah's own modules)
docker run --rm -v "$PWD":/src -w /src --entrypoint sh xiahan2019/olah:0.5.6 \
  -c "pip install -q pytest pytest-asyncio && python -m pytest -q"

# frontend dev server with hot reload; proxies /api to the backend on :8091
pnpm -C frontend install
pnpm -C frontend dev            # http://localhost:5173
pnpm -C frontend check          # svelte-check + tsc
pnpm -C frontend build          # -> ./static (served by the backend)
```

Run the backend with `uvicorn manager.main:app --port 8091`, using a single
worker: jobs and live events live in that process.

## Deploy as a sidecar (Flux / bjw-s app-template)

Add to the olah HelmRelease. The pod already mounts the cache at `/data/repos`
via `persistence.data.globalMounts`, so the sidecar inherits it:

```yaml
    controllers:
      olah:
        containers:
          manager:
            image:
              repository: ghcr.io/niki-on-github/olah-cache-manager
              tag: "latest"   # pin a digest/tag in production
            env:
              - { name: MANAGER_REPOS_PATH,       value: /data/repos }
              - { name: MANAGER_DELETE_ENABLED,   value: "true" }
              - { name: MANAGER_OLAH_URL,         value: http://localhost:8090 }
              - { name: MANAGER_CACHE_SIZE_LIMIT, value: 500G }   # = olah cache-size-limit
              # - name: MANAGER_HF_TOKEN
              #   valueFrom: { secretKeyRef: { name: olah-manager, key: hf-token } }
    service:
      manager:
        controller: olah
        ports:
          http: { port: 8091 }
    ingress:
      manager:
        className: traefik
        annotations:
          traefik.ingress.kubernetes.io/router.entrypoints: websecure
          # REQUIRED: olah's own ingress has no auth; never expose delete/download unauthenticated
          traefik.ingress.kubernetes.io/router.middlewares: "authentication-auth@kubernetescrd"
        hosts:
          - host: olah-manager.${SECRET_DOMAIN}
            paths:
              - { path: /, pathType: Prefix, service: { identifier: manager, port: 8091 } }
        tls:
          - hosts: [olah-manager.${SECRET_DOMAIN}]
```

## Build & release

`.github/workflows/build.yaml` first runs the backend tests (pytest inside the
pinned olah image) and the frontend check/build, then builds multi-arch (`linux/amd64,linux/arm64`) and
pushes `ghcr.io/niki-on-github/olah-cache-manager` on push to `main` and on `v*`
tags (`latest`, semver, and `sha-*` tags). Renovate (`renovate.json`) keeps the
olah base image, the Node build image, the frontend packages and the GitHub Action
versions pinned and up to date.

## License

MIT — see [LICENSE](LICENSE). Reuses eviction helpers from
[olah](https://github.com/vtuber-plan/olah) (MIT).
