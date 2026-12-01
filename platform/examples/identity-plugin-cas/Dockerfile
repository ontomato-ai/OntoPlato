ARG NODE_RUNTIME_IMAGE=node:24-bookworm-slim
FROM ${NODE_RUNTIME_IMAGE}

ENV NODE_ENV=production PLUGIN_HOST=0.0.0.0 PLUGIN_PORT=8091
WORKDIR /app

# Configure internal GitLab NPM registry (or pass SDK_TARBALL for offline builds) without copying SDK source.
COPY package.json ./
ARG NPM_REGISTRY_URL=
ARG SDK_TARBALL=
RUN if [ -n "$SDK_TARBALL" ]; then \
      npm install --omit=dev "$SDK_TARBALL"; \
    elif [ -n "$NPM_REGISTRY_URL" ]; then \
      npm config set @ontomato:registry "$NPM_REGISTRY_URL" && npm install --omit=dev; \
    else \
      npm install --omit=dev; \
    fi

COPY src/ ./src/
COPY sample-roster.json ./sample-roster.json

USER node
EXPOSE 8091
CMD ["node", "src/index.mjs"]
