# ============================================================
# 智能数据治理平台 - 后端 Dockerfile
# Python 3.11 + FastAPI + Uvicorn
# ============================================================

FROM python:3.11-slim

ARG APT_MIRROR=
ARG PIP_INDEX_URL=
# Oracle Instant Client：留空则不安装，镜像保持纯 Thin 模式（支持 Oracle 12.1+）。
# 连接 11.2 时构建传入官方 basic 包地址即可启用 Thick 模式。
ARG ORACLE_INSTANTCLIENT_URL=
ARG ORACLE_CLIENT_DIR=/opt/oracle/instantclient

# 创建非 root 用户
RUN groupadd -r appuser && useradd -r -g appuser appuser

WORKDIR /app

# 安装系统依赖
# 注：SQL Server 源用 pymssql（自带静态 FreeTDS），不需要 Microsoft ODBC 驱动；
# feature/v3-2-0 带来的微软 ODBC 安装链路按本分支 2026-09-24 的驱动决策整体不采纳。
RUN if [ -n "$APT_MIRROR" ]; then \
      sed -i "s#http://deb.debian.org/debian#$APT_MIRROR#g; s#http://deb.debian.org/debian-security#$APT_MIRROR-security#g" /etc/apt/sources.list.d/debian.sources; \
    fi \
    && apt-get update && apt-get install -y \
    gcc \
    libpq-dev \
    curl \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

ENV TZ=Asia/Shanghai \
    APP_TIMEZONE=Asia/Shanghai \
    PGTZ=Asia/Shanghai \
    PYTHONPATH=/app \
    FILE_STORAGE_PATH=/app/storage \
    STORAGE_ROOT=/app/storage \
    ORACLE_CLIENT_LIB_DIR=${ORACLE_CLIENT_DIR}

# 可选：仅当传入 ORACLE_INSTANTCLIENT_URL 时安装；不传则保持 Thin。
RUN if [ -n "$ORACLE_INSTANTCLIENT_URL" ]; then \
      apt-get update && apt-get install -y --no-install-recommends libaio1 unzip \
    && mkdir -p /opt/oracle && cd /opt/oracle \
    && curl -fsSL -o instantclient.zip "$ORACLE_INSTANTCLIENT_URL" \
    && unzip -q instantclient.zip && rm -f instantclient.zip \
    && mkdir -p "$ORACLE_CLIENT_DIR" \
    && cp -a /opt/oracle/instantclient_*/. "$ORACLE_CLIENT_DIR"/ \
    && rm -rf /opt/oracle/instantclient_* \
    && rm -rf /var/lib/apt/lists/* \
    && echo "Oracle Instant Client installed at $ORACLE_CLIENT_DIR"; \
    else \
      echo "Oracle Instant Client skipped (Thin mode: Oracle 12.1+)"; \
    fi

# 安装 Python 依赖（利用 Docker 层缓存）
COPY requirements.txt .
RUN if [ -n "$PIP_INDEX_URL" ]; then \
      pip install --no-cache-dir -i "$PIP_INDEX_URL" -r requirements.txt; \
    else \
      pip install --no-cache-dir -r requirements.txt; \
    fi

# 复制应用代码（保留 root 属主，app 代码只需可读）
COPY . .

# 仅对运行时需要写入的目录赋予 appuser 权限
RUN mkdir -p logs uploads storage \
    && chown appuser:appuser logs uploads storage

USER appuser

EXPOSE 8080

# 健康检查
HEALTHCHECK --interval=30s --timeout=10s --retries=3 \
    CMD curl -f "http://localhost:${APP_HEALTH_PORT:-8080}/health" || exit 1

# 启动命令。BACKEND_WORKERS 控制 API 进程数；每个进程内的 AI 执行并发由
# AI_RUNTIME_MAX_CONCURRENT_EXECUTIONS 控制。
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port 8080 --workers ${BACKEND_WORKERS:-4}"]
