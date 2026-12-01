ARG NODE_RUNTIME_IMAGE=docker.io/library/node:24.21.0-bookworm-slim@sha256:d6aa754f16b3197301076f047b5def2f02ea1dbbc2ca920407d46d7ec7f87b20
FROM ${NODE_RUNTIME_IMAGE} AS dependencies
RUN npm install -g pnpm@9.15.9
ENV npm_config_store_dir=/pnpm/store
COPY sources/ /build/
WORKDIR /build/enterprise
RUN --mount=type=cache,id=pnpm-store,target=/pnpm/store pnpm install --frozen-lockfile --filter @enterprise/identity-plugin-ldap... --prod
COPY workspace/ /build/
RUN --mount=type=cache,id=pnpm-store,target=/pnpm/store pnpm --filter @enterprise/identity-plugin-ldap deploy --prod /out

FROM ${NODE_RUNTIME_IMAGE}
ENV NODE_ENV=production PLUGIN_HOST=0.0.0.0 PLUGIN_PORT=8090
WORKDIR /app
COPY --from=dependencies /out/package.json ./package.json
COPY --from=dependencies /out/node_modules ./node_modules
COPY --from=dependencies /out/src ./src
USER node
RUN node --input-type=module -e "import('./src/plugin.mjs').then((m) => { if (typeof m.createStandardLdapPlugin !== 'function') process.exit(1); })"
EXPOSE 8090
CMD ["node", "src/index.mjs"]
