# --- frontend: Svelte 5 + Vite + Tailwind + shadcn-svelte -> static files --------
FROM --platform=$BUILDPLATFORM docker.io/library/node:22.23.5-alpine@sha256:1314fb30ec37592d5845e5a160d522c0e680972aa534549940b8d73bde88481a AS ui
WORKDIR /src/frontend
RUN corepack enable
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
# vite writes to ../static (see vite.config.ts)
RUN pnpm build

# --- runtime ---------------------------------------------------------------------
# olah-cache-manager builds directly on the olah image so it can reuse olah's own
# cache-eviction primitives (olah.utils.disk_utils). Pinned to the same digest the
# olah mirror deployment runs; Renovate keeps it current.
# renovate: datasource=docker depName=xiahan2019/olah
FROM docker.io/xiahan2019/olah:0.5.6@sha256:907a3dc84c563a8abf1a040a08ac6fb4bd5808544e11f95e6221c5d4249433c7

LABEL org.opencontainers.image.title="olah-cache-manager" \
      org.opencontainers.image.description="Web UI to list, delete and pre-fill olah HuggingFace mirror cache entries" \
      org.opencontainers.image.source="https://github.com/niki-on-github/olah-cache-manager" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MANAGER_REPOS_PATH=/data/repos \
    MANAGER_DELETE_ENABLED=false \
    MANAGER_OLAH_URL=http://localhost:8090 \
    MANAGER_STATIC_DIR=/app/static

WORKDIR /app
COPY manager ./manager
COPY --from=ui /src/static ./static

EXPOSE 8091
# The olah base runs as root; the manager only needs to read/write the cache tree,
# which the pod's fix-permissions initContainer chowns to 1000:1000.
USER 1000:1000

# The olah base sets ENTRYPOINT ["olah-cli"]; replace it so we run our own app.
# A single worker: download jobs and live events are held in this process.
ENTRYPOINT ["python", "-m", "uvicorn"]
CMD ["manager.main:app", "--host", "0.0.0.0", "--port", "8091", "--workers", "1"]
