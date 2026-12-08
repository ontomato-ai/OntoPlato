FROM node:18-alpine AS builder

WORKDIR /app
ARG NPM_REGISTRY=
ENV NODE_OPTIONS=--max-old-space-size=6144 \
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 \
    TZ=Asia/Shanghai

COPY package.json package-lock.json* ./
RUN --mount=type=cache,target=/root/.npm \
    if [ -n "$NPM_REGISTRY" ]; then npm config set registry "$NPM_REGISTRY"; fi \
    && (npm ci --legacy-peer-deps --silent 2>/dev/null || npm install --legacy-peer-deps --silent)

COPY . .

ARG VITE_BASE_PATH=/api/v1/plugins/remote-ui/remote.data_sync_service/ui/
ARG VITE_API_BASE_URL=/api
ARG VITE_APP_TIME_ZONE=Asia/Shanghai
ENV VITE_BASE_PATH=${VITE_BASE_PATH}
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}
ENV VITE_APP_TIME_ZONE=${VITE_APP_TIME_ZONE}
RUN npm run build

# 钉住 nginx 版本：nginx:alpine 的浮动标签在 1.31.5 起改用 pwrite 写 pid 文件，
# 在 CentOS 7 (kernel 3.10) 的默认 seccomp 下返回 EPERM，导致前端崩溃重启。
FROM nginx:1.31.2-alpine

RUN apk add --no-cache tzdata
ENV TZ=Asia/Shanghai

COPY --from=builder /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/nginx.conf

RUN chown -R nginx:nginx /usr/share/nginx/html \
    && chown -R nginx:nginx /var/cache/nginx \
    && chown -R nginx:nginx /var/run \
    && mkdir -p /var/log/nginx && chown -R nginx:nginx /var/log/nginx

USER nginx

EXPOSE 8080

CMD ["nginx", "-g", "daemon off;"]
