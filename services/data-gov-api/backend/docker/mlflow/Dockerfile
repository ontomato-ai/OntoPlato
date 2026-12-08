FROM ghcr.io/mlflow/mlflow:v3.14.0

ENV TZ=Asia/Shanghai \
    PGTZ=Asia/Shanghai

ARG PIP_INDEX_URL=

COPY requirements.txt /tmp/mlflow-postgresql-requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip \
    if [ -n "$PIP_INDEX_URL" ]; then \
      pip install -i "$PIP_INDEX_URL" -r /tmp/mlflow-postgresql-requirements.txt; \
    else \
      pip install -r /tmp/mlflow-postgresql-requirements.txt; \
    fi \
    && rm -f /tmp/mlflow-postgresql-requirements.txt
