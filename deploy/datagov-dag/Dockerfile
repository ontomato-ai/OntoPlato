# Keep the DAG code, contracts and database driver identical to the sync API.
ARG SYNC_IMAGE
ARG NODE_IMAGE=node:24-bookworm-slim
ARG JDK_IMAGE=eclipse-temurin:21-jdk-jammy
ARG JAVA_STAGE=portable
FROM ${NODE_IMAGE} AS node
FROM ${JDK_IMAGE} AS jdk
FROM ${SYNC_IMAGE} AS portable
COPY --from=jdk /opt/java/openjdk /opt/java/openjdk
ENV JAVA_HOME=/opt/java/openjdk

# Offline trixie deployments can reuse the original DataGov scripts runtime.
FROM ${SYNC_IMAGE} AS offline
COPY --from=jdk /etc/java-21-openjdk /etc/java-21-openjdk
COPY --from=jdk /usr/lib/jvm /usr/lib/jvm
COPY --from=jdk /opt/datagov/script-dependencies /opt/datagov/script-dependencies
ARG TARGETARCH
ENV JAVA_HOME=/usr/lib/jvm/java-21-openjdk-${TARGETARCH}

FROM ${JAVA_STAGE} AS worker
COPY --from=node /usr/local/bin/node /usr/local/bin/node
ENV PATH="${JAVA_HOME}/bin:${PATH}" DATA_SYNC_SERVICE_ROLE=worker EXECUTOR_LOOP_HEARTBEAT=/tmp/gewu-dag-heartbeat
WORKDIR /app
COPY bootstrap.py /app/bootstrap.py
USER appuser
RUN node --version && java -version && javac -version && python -c 'from bootstrap import check_runtime; check_runtime()'
ENTRYPOINT ["python", "bootstrap.py"]
HEALTHCHECK --interval=15s --timeout=5s --retries=3 --start-period=45s CMD ["python", "bootstrap.py", "--health"]
