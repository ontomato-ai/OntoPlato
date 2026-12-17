# Data Governance API image:
#   Stage 1: Build the fused governance workbench and sync UI bundles on the build host.
#   Stage 2: Python 3.11 FastAPI + Celery runtime serving both API and fused UI bundles.
ARG NODE_BUILDER_IMAGE=docker.io/library/node:24.24.0@sha256:2eff7bfe375e165896a9398f15ec98647a1882909c9fb31fca16dd3e1dfe3624
ARG PYTHON_RUNTIME_IMAGE=docker.io/library/python:3.11-slim-bookworm
ARG DEBIAN_MIRROR=https://deb.debian.org/debian
ARG DEBIAN_SECURITY_MIRROR=https://deb.debian.org/debian-security
ARG PIP_INDEX_URL=https://pypi.org/simple
ARG NPM_REGISTRY=
ARG ORACLE_INSTANTCLIENT_URL=
ARG ORACLE_CLIENT_DIR=/opt/oracle/instantclient

# Stage 1: Build both governance and sync SPA bundles for the fused mount paths.
FROM --platform=$BUILDPLATFORM ${NODE_BUILDER_IMAGE} AS datagov-ui-builder

ARG NPM_REGISTRY
ENV NODE_OPTIONS=--max-old-space-size=4096 \
    TZ=Asia/Shanghai \
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 \
    VITE_APP_TIME_ZONE=Asia/Shanghai \
    VITE_DATAGOV_SHELL=ontoplato

WORKDIR /build/ui
COPY ui/package.json ui/package-lock.json ./
RUN --mount=type=cache,id=datagov-ui-npm,target=/root/.npm \
    if [ -n "$NPM_REGISTRY" ]; then npm config set registry "$NPM_REGISTRY"; fi \
    && npm ci --legacy-peer-deps --no-audit --no-fund
COPY ui/ .
# Normalize SheetJS MHTML fallback metadata bundled by @vue-office/excel so release
# assets contain no Windows file URL literal.
RUN VITE_DATAGOV_BASE_PATH=/apps/app-datagov-workbench/ \
    VITE_API_BASE_URL=/apps/app-datagov-workbench/api \
    npm run build \
    && find dist -type f -name '*.js' -exec sed -i 's#file:///C:/SheetJS/#/SheetJS/#g' {} + \
    && ! grep -Rqs 'file:///C:/SheetJS/' dist \
    && test -f dist/index.html

WORKDIR /build/sync-ui
COPY sync-ui/package.json sync-ui/package-lock.json ./
RUN --mount=type=cache,id=datagov-sync-ui-npm,target=/root/.npm \
    if [ -n "$NPM_REGISTRY" ]; then npm config set registry "$NPM_REGISTRY"; fi \
    && npm ci --legacy-peer-deps --no-audit --no-fund
COPY sync-ui/ .
RUN VITE_BASE_PATH=/apps/app-datagov-workbench/sync/ \
    VITE_API_BASE_URL=/apps/app-datagov-workbench/api \
    VITE_DATAGOV_SHELL=ontoplato \
    npm run build \
    && test -f dist/index.html

# Stage 2: Python 3.11 runtime.
FROM ${PYTHON_RUNTIME_IMAGE}

ARG DEBIAN_MIRROR
ARG DEBIAN_SECURITY_MIRROR
ARG PIP_INDEX_URL
ARG ORACLE_INSTANTCLIENT_URL
ARG ORACLE_CLIENT_DIR

RUN groupadd -r appuser && useradd -r -g appuser appuser

WORKDIR /app

# SQL Server uses pymssql (bundled FreeTDS); Microsoft ODBC drivers are not required.
RUN --mount=type=bind,source=tools/apt-install.sh,target=/tmp/apt-install.sh \
    echo 'Acquire::Retries "5"; Acquire::http::Timeout "120";' > /etc/apt/apt.conf.d/99retries \
    && /bin/sh /tmp/apt-install.sh "${DEBIAN_MIRROR}" "${DEBIAN_SECURITY_MIRROR}" \
      gcc \
      libpq-dev \
      curl \
      tzdata \
    && rm -rf /var/lib/apt/lists/*

ENV TZ=Asia/Shanghai \
    APP_TIMEZONE=Asia/Shanghai \
    PGTZ=Asia/Shanghai \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    FILE_STORAGE_PATH=/app/storage \
    STORAGE_ROOT=/app/storage \
    DATAGOV_UI_DIST=/app/static/datagov-ui \
    ORACLE_CLIENT_LIB_DIR=${ORACLE_CLIENT_DIR}

# Optional Oracle Instant Client (leave empty to stay in Thin mode for Oracle 12.1+).
RUN if [ -n "$ORACLE_INSTANTCLIENT_URL" ]; then \
      apt-get update && apt-get install -y --no-install-recommends libaio1 unzip \
      && mkdir -p /opt/oracle && cd /opt/oracle \
      && curl -fsSL -o instantclient.zip "$ORACLE_INSTANTCLIENT_URL" \
      && unzip -q instantclient.zip && rm -f instantclient.zip \
      && mkdir -p "$ORACLE_CLIENT_DIR" \
      && cp -a /opt/oracle/instantclient_*/. "$ORACLE_CLIENT_DIR"/ \
      && rm -rf /opt/oracle/instantclient_* /var/lib/apt/lists/*; \
    fi

COPY backend/requirements.txt ./requirements.txt
RUN --mount=type=cache,id=datagov-api-pip,target=/root/.cache/pip \
    pip install --retries 5 --timeout 120 --index-url "${PIP_INDEX_URL}" -r requirements.txt \
    && python -c 'import importlib.util, os; spec = importlib.util.find_spec("dmPython"); site = os.path.dirname(spec.origin) if spec and spec.origin else ""; dirs = [os.path.join(site, n) for n in ("dmpython.libs", "dmssl") if os.path.isdir(os.path.join(site, n))]; open("/etc/ld.so.conf.d/dmpython.conf", "w").write("\n".join(dirs) + ("\n" if dirs else ""))' \
    && ldconfig

COPY backend/ ./
COPY --from=datagov-ui-builder /build/ui/dist /app/static/datagov-ui
COPY --from=datagov-ui-builder /build/sync-ui/dist /app/static/datagov-ui/sync
COPY LICENSE NOTICE /licenses/

RUN mkdir -p logs uploads storage \
    && chown appuser:appuser logs uploads storage

LABEL org.opencontainers.image.source="https://github.com/ontomato-ai/OntoPlato" \
      org.opencontainers.image.licenses="LicenseRef-OntoPlato"

USER appuser

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=10s --retries=3 \
    CMD curl -f "http://localhost:${APP_HEALTH_PORT:-8080}/health" || exit 1

CMD ["sh", "-c", "python -c 'from app.database_schema import prepare_database_schema; prepare_database_schema()' && exec uvicorn app.main:app --host 0.0.0.0 --port 8080 --workers ${BACKEND_WORKERS:-4}"]
