FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=5 \
    TZ=Asia/Shanghai \
    APP_TIMEZONE=Asia/Shanghai \
    PGTZ=Asia/Shanghai

WORKDIR /app
ARG PIP_INDEX_URL=
ARG APT_MIRROR=

RUN if [ -n "$APT_MIRROR" ]; then \
      sed -i "s#http://deb.debian.org/debian#$APT_MIRROR#g; s#http://deb.debian.org/debian-security#$APT_MIRROR-security#g" /etc/apt/sources.list.d/debian.sources; \
    fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && adduser --disabled-password --gecos "" appuser

COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    if [ -n "$PIP_INDEX_URL" ]; then \
      pip install --retries 5 --timeout 120 -i "$PIP_INDEX_URL" -r requirements.txt; \
    else \
      pip install --retries 5 --timeout 120 -r requirements.txt; \
    fi

COPY app ./app
# 目标插件公共模板（GET /application/target-plugins/template 要读它）。
# 少了这行镜像里就没有 plugin_templates/，接口会 500（2026-10-16 实测复现）。
COPY plugin_templates ./plugin_templates
COPY docker-entrypoint.sh /usr/local/bin/data-sync-entrypoint

RUN mkdir -p /app/storage /var/lib/data-sync/exports \
    && chmod +x /usr/local/bin/data-sync-entrypoint \
    && chown -R appuser:appuser /app /var/lib/data-sync

ENTRYPOINT ["/usr/local/bin/data-sync-entrypoint"]

EXPOSE 19081

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "19081"]
