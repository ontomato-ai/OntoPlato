ARG NODE_RUNTIME_IMAGE=docker.io/library/node:24.21.0-bookworm-slim@sha256:d6aa754f16b3197301076f047b5def2f02ea1dbbc2ca920407d46d7ec7f87b20
FROM ${NODE_RUNTIME_IMAGE} AS dependencies
RUN npm install -g pnpm@9.15.9
ENV npm_config_store_dir=/pnpm/store
COPY sources/ /build/
WORKDIR /build/enterprise
RUN --mount=type=cache,id=pnpm-store,target=/pnpm/store pnpm install --frozen-lockfile --filter @enterprise/praxis... --prod
COPY workspace/ /build/
RUN --mount=type=cache,id=pnpm-store,target=/pnpm/store pnpm --filter @enterprise/praxis deploy --prod /out
FROM ${NODE_RUNTIME_IMAGE}
ENV NODE_ENV=production ONTOPRAXIS_HOST=0.0.0.0
WORKDIR /app
COPY --from=dependencies /out/package.json ./package.json
COPY --from=dependencies /out/node_modules ./node_modules
COPY --from=dependencies /out/src ./src
COPY --from=dependencies /out/scripts ./scripts
COPY --from=dependencies /out/migrations ./migrations
COPY --from=dependencies /out/launch.mjs ./launch.mjs
USER node
EXPOSE 18600
CMD ["node", "--import", "tsx", "launch.mjs"]
