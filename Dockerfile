# --- frontend: Svelte 5 + Vite + Tailwind + shadcn-svelte -> static files --------
FROM --platform=$BUILDPLATFORM docker.io/library/node:26.14.0-alpine@sha256:454d0b047f8c94058fee4e5c4c05c6ff84eb61989321c334cbb6f343f295a9eb AS ui
WORKDIR /src/frontend
COPY frontend/package.json frontend/pnpm-lock.yaml ./
# node 25+ no longer ships corepack: install the pnpm version pinned in packageManager.
RUN npm install -g --no-fund --no-audit "$(node -p "require('./package.json').packageManager")"
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
# vite writes to ../static (see vite.config.ts)
RUN pnpm build

# --- runtime ---------------------------------------------------------------------
# olah-cache-manager builds directly on the olah image so it can reuse olah's own
# cache-eviction primitives (olah.utils.disk_utils). Pinned to the same digest the
# olah mirror deployment runs; Renovate keeps it current.
# renovate: datasource=docker depName=xiahan2019/olah
FROM docker.io/xiahan2019/olah:0.5.6@sha256:938ed54a1e18e0ebaab5222a942bd654a668d51c6d7c640e6c57f42698e38201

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
