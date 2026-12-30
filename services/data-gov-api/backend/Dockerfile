# Data Governance API and worker runtime. The native UI ships with the platform SDK.
ARG PYTHON_RUNTIME_IMAGE=docker.io/library/python:3.11-slim-bookworm
ARG DEBIAN_MIRROR=https://deb.debian.org/debian
ARG DEBIAN_SECURITY_MIRROR=https://deb.debian.org/debian-security
ARG PIP_INDEX_URL=https://pypi.org/simple
ARG ORACLE_INSTANTCLIENT_URL=
ARG ORACLE_CLIENT_DIR=/opt/oracle/instantclient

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
