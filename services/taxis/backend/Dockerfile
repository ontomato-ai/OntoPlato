ARG NODE_REGISTRY=public.ecr.aws/docker/library
FROM ${NODE_REGISTRY}/node:24-alpine AS dependencies
WORKDIR /app
COPY package*.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund

FROM dependencies AS checks
COPY tsconfig*.json ./
COPY verify-results.mjs ./
COPY migrations ./migrations
COPY src ./src
COPY test ./test
CMD ["sh", "-ec", "npm run typecheck && npm test"]

FROM checks AS build
RUN npm run build && npm prune --omit=dev --no-audit --no-fund --ignore-scripts

FROM public.ecr.aws/docker/library/node:24-alpine
WORKDIR /app
COPY --from=build /app/node_modules ./node_modules
COPY --from=build /app/dist ./dist
COPY package.json ./
COPY migrations ./migrations
USER node
CMD ["node", "dist/main.js"]
