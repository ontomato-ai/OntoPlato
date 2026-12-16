# Sync Engine image: Python 3.11 FastAPI API and release worker.
ARG PYTHON_RUNTIME_IMAGE=docker.io/library/python:3.11-slim-bookworm
ARG DEBIAN_MIRROR=https://deb.debian.org/debian
ARG DEBIAN_SECURITY_MIRROR=https://deb.debian.org/debian-security
ARG PIP_INDEX_URL=https://pypi.org/simple

FROM ${PYTHON_RUNTIME_IMAGE}

ARG DEBIAN_MIRROR
ARG DEBIAN_SECURITY_MIRROR
ARG PIP_INDEX_URL

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=5 \
    TZ=Asia/Shanghai \
    APP_TIMEZONE=Asia/Shanghai \
    PGTZ=Asia/Shanghai

WORKDIR /app

RUN --mount=type=bind,source=tools/apt-install.sh,target=/tmp/apt-install.sh \
    echo 'Acquire::Retries "5"; Acquire::http::Timeout "120";' > /etc/apt/apt.conf.d/99retries \
    && /bin/sh /tmp/apt-install.sh "${DEBIAN_MIRROR}" "${DEBIAN_SECURITY_MIRROR}" \
      tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && adduser --disabled-password --gecos "" appuser

COPY backend/requirements.txt ./requirements.txt
RUN --mount=type=cache,id=sync-engine-pip,target=/root/.cache/pip \
    pip install --retries 5 --timeout 120 --index-url "${PIP_INDEX_URL}" -r requirements.txt

COPY backend/app ./app
# Target plugin templates read by GET /application/target-plugins/template.
COPY backend/plugin_templates ./plugin_templates
COPY backend/docker-entrypoint.sh /usr/local/bin/data-sync-entrypoint
COPY LICENSE NOTICE /licenses/

RUN mkdir -p /app/storage /var/lib/data-sync/exports \
    && chmod +x /usr/local/bin/data-sync-entrypoint \
    && chown -R appuser:appuser /app /var/lib/data-sync

LABEL org.opencontainers.image.source="https://github.com/ontomato-ai/OntoPlato" \
      org.opencontainers.image.licenses="LicenseRef-OntoPlato"

ENTRYPOINT ["/usr/local/bin/data-sync-entrypoint"]

EXPOSE 19081

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "19081"]
